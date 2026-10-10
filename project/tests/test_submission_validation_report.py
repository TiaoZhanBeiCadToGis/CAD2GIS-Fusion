from __future__ import annotations

import importlib.util
import json
import os
import shutil
import sys
from pathlib import Path

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "build_submission_validation_report.py"


def load_report_module():
    spec = importlib.util.spec_from_file_location("build_submission_validation_report", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_runtime_paths_keep_generated_files_under_requested_directory(tmp_path):
    module = load_report_module()
    repo = tmp_path / "repo"
    output = tmp_path / "review" / "validation"
    python = tmp_path / "runtime" / "python.exe"

    paths = module.build_runtime_paths(
        repo_root=repo,
        output_dir=output,
        python_executable=python,
    )

    assert paths.repo == repo.resolve()
    assert paths.output == output.resolve()
    assert paths.machine == output.resolve() / "机器可读验证结果"
    assert paths.junit == output.resolve() / "机器可读验证结果" / "pytest_results.xml"
    assert paths.python == python.resolve()


def test_default_output_uses_repository_ignored_output_area(tmp_path):
    module = load_report_module()

    paths = module.build_runtime_paths(repo_root=tmp_path)

    assert paths.output == (tmp_path / "project" / "data" / "output" / "validation_report").resolve()


def test_resolve_git_executable_accepts_explicit_existing_file(tmp_path):
    module = load_report_module()
    executable = tmp_path / "portable-git.exe"
    executable.write_bytes(b"")

    assert module.resolve_git_executable(executable) == executable.resolve()


def test_resolve_git_executable_reports_missing_explicit_file(tmp_path):
    module = load_report_module()

    with pytest.raises(FileNotFoundError, match="Git executable"):
        module.resolve_git_executable(tmp_path / "missing-git.exe")


def test_parse_args_exposes_portable_output_and_runtime_overrides(tmp_path):
    module = load_report_module()
    output = tmp_path / "bundle"
    python = tmp_path / "python.exe"
    git = tmp_path / "git.exe"

    args = module.parse_args(
        [
            "--output-dir",
            str(output),
            "--python",
            str(python),
            "--git",
            str(git),
        ]
    )

    assert args.output_dir == output
    assert args.python == python
    assert args.git == git


def test_parse_junit_does_not_invent_warning_counts(tmp_path):
    module = load_report_module()
    junit = tmp_path / "pytest.xml"
    junit.write_text(
        '<testsuite tests="2" failures="0" errors="0" skipped="1" time="1.25">'
        '<testcase classname="suite" name="ok" />'
        '<testcase classname="suite" name="optional"><skipped message="fixture unavailable" /></testcase>'
        '</testsuite>',
        encoding="utf-8",
    )

    summary = module.parse_junit(junit)

    assert summary["passed"] == 1
    assert summary["skipped"] == 1
    assert summary["warnings"] is None
    assert summary["warnings_source"] == "not captured by JUnit XML"


def test_pytest_command_binds_junit_to_the_current_run(tmp_path):
    module = load_report_module()
    paths = module.build_runtime_paths(
        repo_root=tmp_path / "repo",
        output_dir=tmp_path / "evidence",
        python_executable=tmp_path / "python.exe",
    )
    command = module.build_pytest_command(paths)

    assert command[:3] == [str(paths.python), "-m", "pytest"]
    assert str(paths.project / "tests") in command
    assert f"--junitxml={paths.junit}" in command
    assert any(part.startswith("--basetemp=") for part in command)


def test_verification_status_rejects_test_failures_and_dirty_worktree():
    module = load_report_module()
    passing = {
        "junit": {"status": "PASS"},
        "test_execution": {"returncode": 0},
        "comparison": {"ok": True},
        "invariants": [{"status": "PASS"}],
        "worktree_clean": True,
        "expected_git_head": "a" * 40,
    }
    passing["test_execution"]["git_head"] = "a" * 40

    assert module.verification_status(**passing) == "PASS"
    assert module.verification_status(**{**passing, "junit": {"status": "FAIL"}}) == "FAIL"
    assert module.verification_status(**{**passing, "worktree_clean": False}) == "FAIL"
    assert module.verification_status(
        **{**passing, "test_execution": {"returncode": 0, "git_head": "different"}}
    ) == "FAIL"
    assert module.verification_status(
        **{**passing, "expected_git_head": "", "test_execution": {"returncode": 0, "git_head": ""}}
    ) == "FAIL"


def test_collect_git_snapshot_rejects_non_repository(tmp_path):
    module = load_report_module()
    git = shutil.which("git")
    if git is None:
        pytest.skip("Git is unavailable")

    with pytest.raises(RuntimeError, match="Git command failed"):
        module.collect_git_snapshot(Path(git), tmp_path)


def test_json_command_failure_preserves_structured_evidence(tmp_path):
    module = load_report_module()
    result = module.run_json_evidence(
        [sys.executable, "-c", "import json,sys; print(json.dumps({'ok': False})); sys.exit(3)"],
        cwd=tmp_path,
        env=dict(os.environ),
    )

    assert result["returncode"] == 3
    assert result["payload"] == {"ok": False}
    assert result["ok"] is False


def test_failed_validator_writes_machine_readable_fail_bundle(tmp_path):
    module = load_report_module()
    paths = module.build_runtime_paths(
        repo_root=tmp_path / "repo",
        output_dir=tmp_path / "evidence",
        python_executable=sys.executable,
    )
    paths.machine.mkdir(parents=True)
    environment = {
        "generated_at": "2026-10-09T12:00:00+08:00",
        "git": {"head": "a" * 40, "worktree_clean": True},
        "test_execution": {"returncode": 0, "git_head": "a" * 40},
    }
    commands = {
        "delivery_validation": {
            "ok": False,
            "returncode": 2,
            "payload": {"ok": False, "reason": "regression"},
            "stderr": "failed",
        }
    }

    summary = module.write_failed_bundle(
        paths,
        junit={"status": "PASS"},
        environment=environment,
        command_results=commands,
    )

    assert summary["verification_status"] == "FAIL"
    assert (paths.machine / "verification_summary.json").is_file()
    assert json.loads((paths.machine / "delivery_validation.json").read_text(encoding="utf-8"))["ok"] is False
