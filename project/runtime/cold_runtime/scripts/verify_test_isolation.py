#!/usr/bin/env python3
"""Run a test command twice and fail if it pollutes protected repository state."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
from typing import Sequence


REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PROTECTED_PATH = "project/config/active_learning_feedback.jsonl"


def _arguments(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Run a command repeatedly and verify that protected files and Git "
            "worktree status remain unchanged."
        )
    )
    parser.add_argument("--repo-root", type=Path, default=REPOSITORY_ROOT)
    parser.add_argument(
        "--protected",
        action="append",
        default=None,
        help=(
            "Repository-relative file to protect; repeat for multiple files. "
            f"Defaults to {DEFAULT_PROTECTED_PATH}."
        ),
    )
    parser.add_argument("--runs", type=int, default=2)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    if args.command[:1] == ["--"]:
        args.command = args.command[1:]
    if args.runs < 2:
        parser.error("--runs must be at least 2")
    if not args.command:
        parser.error("a command is required after --")
    if args.protected is None:
        args.protected = [DEFAULT_PROTECTED_PATH]
    return args


def _file_snapshot(path: Path) -> tuple[bool, int | None, str | None]:
    if not path.is_file():
        return False, None, None
    payload = path.read_bytes()
    return True, len(payload), hashlib.sha256(payload).hexdigest().upper()


def _git_status(repository: Path) -> tuple[str, ...]:
    result = subprocess.run(
        ["git", "status", "--porcelain=v1", "--untracked-files=all"],
        cwd=repository,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        message = result.stderr.strip() or "git status failed"
        raise RuntimeError(message)
    return tuple(line for line in result.stdout.splitlines() if line)


def _resolve_protected(repository: Path, references: Sequence[str]) -> dict[str, Path]:
    resolved: dict[str, Path] = {}
    for reference in references:
        path = (repository / reference).resolve()
        try:
            relative = path.relative_to(repository)
        except ValueError as exc:
            raise ValueError(f"protected path leaves repository: {reference}") from exc
        key = relative.as_posix()
        resolved[key] = path
    return resolved


def _changed_status(before: tuple[str, ...], after: tuple[str, ...]) -> str:
    additions = [line for line in after if line not in before]
    removals = [f"REMOVED:{line}" for line in before if line not in after]
    return ";".join([*additions, *removals]) or "UNKNOWN"


def run_gate(
    repository: Path,
    protected_references: Sequence[str],
    command: Sequence[str],
    *,
    runs: int,
) -> dict[str, object]:
    repository = repository.resolve(strict=True)
    protected = _resolve_protected(repository, protected_references)
    baseline_files = {key: _file_snapshot(path) for key, path in protected.items()}
    baseline_status = _git_status(repository)
    errors: list[str] = []
    runs_completed = 0

    for run_number in range(1, runs + 1):
        result = subprocess.run(list(command), cwd=repository, check=False)
        runs_completed = run_number
        if result.returncode != 0:
            errors.append(
                f"COMMAND_FAILED:run={run_number}:exit={result.returncode}"
            )
            break

        changed_files = [
            key
            for key, path in protected.items()
            if _file_snapshot(path) != baseline_files[key]
        ]
        if changed_files:
            errors.extend(
                f"PROTECTED_FILE_CHANGED:{reference}"
                for reference in changed_files
            )
            break

        current_status = _git_status(repository)
        if current_status != baseline_status:
            errors.append(
                f"GIT_STATUS_CHANGED:{_changed_status(baseline_status, current_status)}"
            )
            break

    return {
        "ok": not errors,
        "runs_requested": runs,
        "runs_completed": runs_completed,
        "errors": errors,
    }


def main(argv: Sequence[str] | None = None) -> int:
    args = _arguments(argv)
    try:
        report = run_gate(
            args.repo_root,
            args.protected,
            args.command,
            runs=args.runs,
        )
    except (OSError, RuntimeError, ValueError) as exc:
        report = {
            "ok": False,
            "runs_requested": args.runs,
            "runs_completed": 0,
            "errors": [f"GATE_ERROR:{exc}"],
        }
    print(json.dumps(report, ensure_ascii=False, separators=(",", ":")))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
