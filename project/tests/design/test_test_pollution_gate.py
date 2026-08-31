from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys


PROJECT_ROOT = Path(__file__).resolve().parents[2]
POLLUTION_GATE = PROJECT_ROOT / "scripts" / "verify_test_isolation.py"


def _initialise_repository(tmp_path: Path) -> tuple[Path, Path]:
    repository = tmp_path / "repository"
    repository.mkdir()
    subprocess.run(["git", "init", "--quiet"], cwd=repository, check=True)
    subprocess.run(
        ["git", "config", "user.name", "Pollution Gate Test"],
        cwd=repository,
        check=True,
    )
    subprocess.run(
        ["git", "config", "user.email", "pollution-gate@example.invalid"],
        cwd=repository,
        check=True,
    )
    protected = repository / "project" / "config" / "feedback.jsonl"
    protected.parent.mkdir(parents=True)
    protected.write_text('{"reviewed": true}\n', encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repository, check=True)
    subprocess.run(
        ["git", "commit", "--quiet", "-m", "baseline"],
        cwd=repository,
        check=True,
    )
    return repository, protected


def _run_gate(repository: Path, command: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            str(POLLUTION_GATE),
            "--repo-root",
            str(repository),
            "--protected",
            "project/config/feedback.jsonl",
            "--runs",
            "2",
            "--",
            *command,
        ],
        cwd=repository,
        capture_output=True,
        text=True,
        check=False,
    )


def _report(result: subprocess.CompletedProcess[str]) -> dict[str, object]:
    return json.loads(result.stdout.splitlines()[-1])


def test_gate_runs_command_twice_when_repository_is_unchanged(tmp_path: Path):
    repository, protected = _initialise_repository(tmp_path)
    before = protected.read_bytes()

    result = _run_gate(repository, [sys.executable, "-c", "pass"])

    assert result.returncode == 0, result.stderr
    assert _report(result) == {
        "ok": True,
        "runs_requested": 2,
        "runs_completed": 2,
        "errors": [],
    }
    assert protected.read_bytes() == before


def test_gate_fails_after_command_changes_protected_feedback(tmp_path: Path):
    repository, protected = _initialise_repository(tmp_path)
    mutation = (
        "from pathlib import Path; "
        f"Path({str(protected)!r}).write_text('polluted\\n', encoding='utf-8')"
    )

    result = _run_gate(repository, [sys.executable, "-c", mutation])

    assert result.returncode == 1
    report = _report(result)
    assert report["runs_completed"] == 1
    assert report["errors"] == [
        "PROTECTED_FILE_CHANGED:project/config/feedback.jsonl"
    ]


def test_gate_fails_when_command_adds_other_worktree_pollution(tmp_path: Path):
    repository, _ = _initialise_repository(tmp_path)
    unexpected = repository / "unexpected.txt"
    mutation = (
        "from pathlib import Path; "
        f"Path({str(unexpected)!r}).write_text('polluted\\n', encoding='utf-8')"
    )

    result = _run_gate(repository, [sys.executable, "-c", mutation])

    assert result.returncode == 1
    report = _report(result)
    assert report["runs_completed"] == 1
    assert report["errors"] == ["GIT_STATUS_CHANGED:?? unexpected.txt"]
