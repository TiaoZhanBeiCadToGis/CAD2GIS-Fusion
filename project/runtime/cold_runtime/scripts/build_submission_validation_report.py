#!/usr/bin/env python3
"""Build a reproducible FiberWeave validation evidence bundle.

The tool runs the selected pytest suite itself, then records the current Git
state, delivery checks, semantic-baseline comparison and cryptographic hashes.
It deliberately produces machine-readable evidence rather than a one-off Word
document whose prose can drift away from the underlying results.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any


DEFAULT_REPO = Path(__file__).resolve().parents[2]
LAYERS = ("SITE", "BOITE", "PTECH", "IMB", "CABLE", "INFRASTRUCTURE", "ZPM", "ZNRO")


@dataclass(frozen=True)
class RuntimePaths:
    repo: Path
    project: Path
    output: Path
    machine: Path
    temporary: Path
    junit: Path
    python: Path
    contract: Path
    baseline: Path
    final_root: Path


def _default_python(project: Path) -> Path:
    candidates = (
        project / ".venv" / "Scripts" / "python.exe",
        project / ".venv" / "bin" / "python",
    )
    return next((path for path in candidates if path.is_file()), Path(sys.executable))


def build_runtime_paths(
    *,
    repo_root: str | Path = DEFAULT_REPO,
    output_dir: str | Path | None = None,
    python_executable: str | Path | None = None,
) -> RuntimePaths:
    repo = Path(repo_root).expanduser().resolve()
    project = repo / "project"
    output = (
        Path(output_dir).expanduser().resolve()
        if output_dir is not None
        else project / "data" / "output" / "validation_report"
    )
    machine = output / "机器可读验证结果"
    python = (
        Path(python_executable).expanduser().resolve()
        if python_executable is not None
        else _default_python(project).resolve()
    )
    return RuntimePaths(
        repo=repo,
        project=project,
        output=output,
        machine=machine,
        temporary=project / "data" / "output" / "_tmp" / "submission_validation_report",
        junit=machine / "pytest_results.xml",
        python=python,
        contract=project / "config" / "delivery_regression_contract.json",
        baseline=project / "config" / "baselines" / "delivery_model_walk_20260909.json",
        final_root=project / "data" / "output" / "final",
    )


def resolve_git_executable(explicit: str | Path | None = None) -> Path:
    candidate = explicit or os.environ.get("FIBERWEAVE_GIT")
    if candidate is not None:
        path = Path(candidate).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f"Git executable does not exist: {path}")
        return path
    discovered = shutil.which("git")
    if discovered is None:
        raise FileNotFoundError("Git executable was not found. Pass --git or set FIBERWEAVE_GIT.")
    return Path(discovered).resolve()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run FiberWeave verification and build a machine-readable evidence bundle."
    )
    parser.add_argument("--repo-root", type=Path, default=DEFAULT_REPO)
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--python", type=Path, help="Python executable used for verification")
    parser.add_argument("--git", type=Path, help="Git executable; defaults to PATH or FIBERWEAVE_GIT")
    return parser.parse_args(argv)


def isolated_env(git: Path) -> dict[str, str]:
    env = dict(os.environ)
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["PATH"] = str(git.parent) + os.pathsep + env.get("PATH", "")
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def write_json(path: Path, payload: Any) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def run_json_evidence(command: list[str], *, cwd: Path, env: dict[str, str]) -> dict[str, Any]:
    result = subprocess.run(
        command,
        cwd=cwd,
        env=env,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        check=False,
    )
    payload = None
    parse_error = None
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        parse_error = str(exc)
    return {
        "command": command,
        "returncode": result.returncode,
        "ok": result.returncode == 0 and isinstance(payload, dict),
        "payload": payload,
        "stdout": result.stdout,
        "stderr": result.stderr,
        "parse_error": parse_error,
    }


def git_text(git: Path, repo: Path, *args: str) -> str:
    result = subprocess.run(
        [str(git), *args],
        cwd=repo,
        env=isolated_env(git),
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"Git command failed ({result.returncode}): {' '.join(args)}\n{result.stderr}"
        )
    value = result.stdout.strip()
    if not value and args[:2] in {("rev-parse", "HEAD"), ("rev-parse", "origin/main")}:
        raise RuntimeError(f"Git command returned no commit: {' '.join(args)}")
    return value


def collect_git_snapshot(git: Path, repo: Path) -> dict[str, Any]:
    status_lines = git_text(git, repo, "status", "--porcelain").splitlines()
    return {
        "branch": git_text(git, repo, "branch", "--show-current"),
        "head": git_text(git, repo, "rev-parse", "HEAD"),
        "origin_main": git_text(git, repo, "rev-parse", "origin/main"),
        "worktree_clean": len(status_lines) == 0,
        "worktree_change_count": len(status_lines),
    }


def build_pytest_command(paths: RuntimePaths) -> list[str]:
    return [
        str(paths.python),
        "-m",
        "pytest",
        str(paths.project / "tests"),
        "-q",
        "-p",
        "no:cacheprovider",
        f"--basetemp={paths.temporary / 'pytest'}",
        f"--junitxml={paths.junit}",
    ]


def run_test_suite(
    paths: RuntimePaths,
    *,
    git: Path,
    env: dict[str, str],
) -> dict[str, Any]:
    paths.machine.mkdir(parents=True, exist_ok=True)
    paths.temporary.mkdir(parents=True, exist_ok=True)
    paths.junit.unlink(missing_ok=True)
    command = build_pytest_command(paths)
    started_at = datetime.now().astimezone()
    result = subprocess.run(command, cwd=paths.repo, env=env, check=False)
    finished_at = datetime.now().astimezone()
    if not paths.junit.is_file():
        raise RuntimeError("pytest did not produce the required JUnit XML evidence")
    return {
        "command": command,
        "returncode": result.returncode,
        "started_at": started_at.isoformat(timespec="seconds"),
        "finished_at": finished_at.isoformat(timespec="seconds"),
        "git_head": git_text(git, paths.repo, "rev-parse", "HEAD"),
    }


def parse_junit(path: Path) -> dict[str, Any]:
    root = ET.parse(path).getroot()
    suites = [root] if root.tag == "testsuite" else list(root.findall(".//testsuite"))
    totals = {key: 0 for key in ("tests", "failures", "errors", "skipped")}
    duration = 0.0
    skipped: list[dict[str, str]] = []
    for suite in suites:
        for key in totals:
            totals[key] += int(suite.get(key, "0"))
        duration += float(suite.get("time", "0") or 0)
        for case in suite.findall("testcase"):
            node = case.find("skipped")
            if node is not None:
                skipped.append(
                    {
                        "test": f"{case.get('classname', '')}::{case.get('name', '')}",
                        "reason": node.get("message", "condition not met"),
                    }
                )
    totals["passed"] = totals["tests"] - totals["failures"] - totals["errors"] - totals["skipped"]
    return {
        **totals,
        "duration_seconds": round(duration, 3),
        "warnings": None,
        "warnings_source": "not captured by JUnit XML",
        "status": "PASS" if totals["failures"] == 0 and totals["errors"] == 0 else "FAIL",
        "skipped_cases": skipped,
    }


def package_versions(paths: RuntimePaths) -> dict[str, str | None]:
    code = """
import importlib.metadata as m, json, sys
names = ['pytest', 'pandas', 'geopandas', 'shapely', 'pyproj', 'ezdxf']
versions = {'python': sys.version.split()[0]}
for name in names:
    try:
        versions[name] = m.version(name)
    except m.PackageNotFoundError:
        versions[name] = None
print(json.dumps(versions))
"""
    result = subprocess.run(
        [str(paths.python), "-c", code],
        cwd=paths.repo,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        check=True,
    )
    return json.loads(result.stdout)


def flatten_invariants(validation: dict[str, Any]) -> list[dict[str, Any]]:
    morocco = validation["morocco"]
    indonesia = validation["indonesia"]
    rows = [
        ("Morocco", "FDT归入SITE", len(morocco["fdts"]), 1, "count"),
        ("Morocco", "FDT连接正式光缆", morocco["linked_cables"], 7, "count"),
        ("Morocco", "FDT源端口证据", morocco["unique_source_ports"], 7, "count"),
        ("Morocco", "IMB服务关系未解析", morocco["imb_unresolved_service_relation"], 0, "count"),
        ("Morocco", "CABLE未被基础设施覆盖长度", morocco["max_uncovered_cable_length"], 0, "metre"),
        ("Indonesia", "FDT归入SITE", len(indonesia["fdts"]), 2, "count"),
        ("Indonesia", "Homepass对象", indonesia["homepass_service_relationships"]["homepasses"], 682, "count"),
        ("Indonesia", "FAT与PTECH精确共点", indonesia["fat_ptech_exact"], 43, "count"),
        ("Indonesia", "FAT为正式CABLE端点", indonesia["fat_cable_evidence"]["fat_formal_cable_endpoint_exact"], 43, "count"),
        ("Indonesia", "正式光缆", indonesia["cable_delivery"]["formal_optical_cable"], 43, "count"),
        ("Indonesia", "正式光缆被基础设施连续覆盖", indonesia["infrastructure_delivery"]["formal_cable_covered"], 43, "count"),
        ("Indonesia", "基础设施两端均关联PTECH", indonesia["infrastructure_delivery"]["both_ptech_endpoints"], 31, "count"),
        ("Indonesia", "线路装配审核队列", indonesia["cable_review"]["assembly"], 0, "count"),
        ("Indonesia", "线路交付审核队列", indonesia["cable_review"]["delivery"], 0, "count"),
    ]
    return [
        {
            "country": country,
            "invariant": name,
            "actual": actual,
            "expected": expected,
            "unit": unit,
            "status": "PASS" if actual == expected else "FAIL",
        }
        for country, name, actual, expected, unit in rows
    ]


def verification_status(
    *,
    junit: dict[str, Any],
    test_execution: dict[str, Any],
    comparison: dict[str, Any],
    invariants: list[dict[str, Any]],
    worktree_clean: bool,
    expected_git_head: str,
) -> str:
    valid_head = bool(re.fullmatch(r"[0-9a-fA-F]{40,64}", expected_git_head))
    passed = (
        junit.get("status") == "PASS"
        and test_execution.get("returncode") == 0
        and comparison.get("ok") is True
        and all(row.get("status") == "PASS" for row in invariants)
        and worktree_clean
        and valid_head
        and test_execution.get("git_head") == expected_git_head
    )
    return "PASS" if passed else "FAIL"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def write_machine_bundle(
    paths: RuntimePaths,
    *,
    validation: dict[str, Any],
    comparison: dict[str, Any],
    junit: dict[str, Any],
    environment: dict[str, Any],
) -> dict[str, Any]:
    contract = json.loads(paths.contract.read_text(encoding="utf-8"))
    invariants = flatten_invariants(validation)
    write_json(paths.machine / "delivery_validation.json", validation)
    write_json(paths.machine / "baseline_comparison.json", comparison)
    write_json(paths.machine / "environment.json", environment)
    write_json(paths.machine / "test_run_summary.json", junit)

    with (paths.machine / "layer_counts.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=["country", "layer", "actual", "expected", "status"])
        writer.writeheader()
        for country in ("Morocco", "Indonesia"):
            actual = validation["regression_contract"]["countries"][country]["layer_counts"]
            expected = contract["countries"][country]["layer_counts"]
            for layer in LAYERS:
                writer.writerow(
                    {
                        "country": country,
                        "layer": layer,
                        "actual": actual[layer],
                        "expected": expected[layer],
                        "status": "PASS" if actual[layer] == expected[layer] else "FAIL",
                    }
                )

    with (paths.machine / "invariant_results.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=["country", "invariant", "actual", "expected", "unit", "status"])
        writer.writeheader()
        writer.writerows(invariants)

    for country in ("Morocco", "Indonesia"):
        shutil.copy2(
            paths.final_root / country / "conversion_manifest.json",
            paths.machine / f"{country}_conversion_manifest.json",
        )

    status = verification_status(
        junit=junit,
        test_execution=environment["test_execution"],
        comparison=comparison,
        invariants=invariants,
        worktree_clean=environment["git"]["worktree_clean"],
        expected_git_head=environment["git"]["head"],
    )
    summary = {
        "schema_version": 2,
        "generated_at": environment["generated_at"],
        "system": "FiberWeave",
        "verification_status": status,
        "scope": {
            "automated_test_suite": True,
            "fixed_delivery_regression": ["Morocco", "Indonesia"],
            "semantic_fingerprint_comparison": True,
            "human_ground_truth_accuracy": False,
            "unseen_drawing_generalization": False,
        },
        "tests": junit,
        "delivery_contract": validation["regression_contract"],
        "baseline_comparison": comparison,
        "selected_invariants": invariants,
        "interpretation": (
            "PASS means the test suite executed by this run succeeded, the pre-run worktree was clean, "
            "and the fixed deliveries matched their declared regression and semantic baselines. It is "
            "not a claim of whole-domain recognition accuracy or unseen-drawing generalization."
        ),
    }
    write_json(paths.machine / "verification_summary.json", summary)
    return summary


def write_failed_bundle(
    paths: RuntimePaths,
    *,
    junit: dict[str, Any],
    environment: dict[str, Any],
    command_results: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Persist structured evidence even when a validator cannot complete."""
    write_json(paths.machine / "environment.json", environment)
    write_json(paths.machine / "test_run_summary.json", junit)
    write_json(paths.machine / "validation_command_results.json", command_results)
    for name, evidence in command_results.items():
        payload = evidence.get("payload")
        write_json(
            paths.machine / f"{name}.json",
            payload if isinstance(payload, dict) else {"available": False, "evidence": evidence},
        )
    reasons = []
    if junit.get("status") != "PASS" or environment["test_execution"].get("returncode") != 0:
        reasons.append("automated test suite failed")
    if not environment["git"].get("worktree_clean"):
        reasons.append("pre-run worktree was not clean")
    if environment["test_execution"].get("git_head") != environment["git"].get("head"):
        reasons.append("Git HEAD changed during verification")
    reasons.extend(
        f"{name} command failed or returned invalid JSON"
        for name, evidence in command_results.items()
        if not evidence.get("ok")
    )
    summary = {
        "schema_version": 2,
        "generated_at": environment["generated_at"],
        "system": "FiberWeave",
        "verification_status": "FAIL",
        "scope": {
            "automated_test_suite": True,
            "fixed_delivery_regression": ["Morocco", "Indonesia"],
            "semantic_fingerprint_comparison": True,
            "human_ground_truth_accuracy": False,
            "unseen_drawing_generalization": False,
        },
        "tests": junit,
        "failure_reasons": reasons or ["verification evidence was incomplete"],
        "interpretation": "FAIL evidence is preserved for diagnosis; it must not be published as a passing validation.",
    }
    write_json(paths.machine / "verification_summary.json", summary)
    return summary


def finalize_manifests(paths: RuntimePaths) -> None:
    files = sorted(
        path
        for path in paths.machine.iterdir()
        if path.is_file() and path.name not in {"artifact_manifest.json", "SHA256SUMS.txt"}
    )
    artifacts = [
        {
            "path": path.relative_to(paths.output).as_posix(),
            "size_bytes": path.stat().st_size,
            "sha256": sha256(path),
        }
        for path in files
    ]
    write_json(
        paths.machine / "artifact_manifest.json",
        {
            "schema_version": 1,
            "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "files": artifacts,
        },
    )
    checksum_files = files + [paths.machine / "artifact_manifest.json"]
    lines = [f"{sha256(path)}  {path.relative_to(paths.output).as_posix()}" for path in checksum_files]
    (paths.machine / "SHA256SUMS.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    paths = build_runtime_paths(
        repo_root=args.repo_root,
        output_dir=args.output_dir,
        python_executable=args.python,
    )
    git = resolve_git_executable(args.git)
    git_snapshot = collect_git_snapshot(git, paths.repo)
    env = isolated_env(git)
    test_execution = run_test_suite(paths, git=git, env=env)
    validation_evidence = run_json_evidence(
        [str(paths.python), str(paths.project / "scripts" / "validate_current_deliveries.py")],
        cwd=paths.repo,
        env=env,
    )
    comparison_evidence = run_json_evidence(
        [
            str(paths.python),
            str(paths.project / "scripts" / "compare_delivery_baseline.py"),
            "--baseline",
            str(paths.baseline),
            "--candidate-root",
            str(paths.final_root),
        ],
        cwd=paths.repo,
        env=env,
    )
    junit = parse_junit(paths.junit)
    environment = {
        "schema_version": 2,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "packages": package_versions(paths),
        "git": git_snapshot,
        "test_execution": test_execution,
    }
    command_results = {
        "delivery_validation": validation_evidence,
        "baseline_comparison": comparison_evidence,
    }
    if all(evidence["ok"] for evidence in command_results.values()):
        summary = write_machine_bundle(
            paths,
            validation=validation_evidence["payload"],
            comparison=comparison_evidence["payload"],
            junit=junit,
            environment=environment,
        )
        write_json(paths.machine / "validation_command_results.json", command_results)
    else:
        summary = write_failed_bundle(
            paths,
            junit=junit,
            environment=environment,
            command_results=command_results,
        )
    finalize_manifests(paths)
    print(
        json.dumps(
            {"machine_results": str(paths.machine), "status": summary["verification_status"]},
            ensure_ascii=True,
        )
    )
    return 0 if summary["verification_status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
