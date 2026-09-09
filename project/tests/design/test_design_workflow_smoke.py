from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest

from tests.design.test_design_workspace import job_dir as workspace_job_dir


SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "analyze_design_delivery.py"


@pytest.fixture
def completed_job_dir(tmp_path):
    return workspace_job_dir.__wrapped__(tmp_path)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def test_cli_analyzes_delivery_without_mutating_source(completed_job_dir, tmp_path):
    source = completed_job_dir / "gpkg" / "facts.gpkg"
    before = _sha256(source)
    manifest = completed_job_dir / "conversion_manifest.json"
    manifest_before = _sha256(manifest)
    json_output = tmp_path / "analysis.json"

    result = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            str(completed_job_dir),
            "--analyze",
            "--json-out",
            str(json_output),
        ],
        cwd=SCRIPT.parents[1],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )

    assert result.returncode == 0, result.stderr
    summary = json.loads(result.stdout)
    assert summary["stage"] == "GAPS_ANALYZED"
    assert summary["counts"] == {
        "SUSPECT_CABLE": 1,
        "UNCONNECTED_PREMISE": 1,
    }
    assert json.loads(json_output.read_text(encoding="utf-8")) == summary
    assert _sha256(source) == before
    assert _sha256(manifest) == manifest_before


def test_cli_reports_machine_readable_error_for_missing_delivery(tmp_path):
    result = subprocess.run(
        [sys.executable, str(SCRIPT), str(tmp_path / "missing"), "--analyze"],
        cwd=SCRIPT.parents[1],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )

    assert result.returncode == 2
    error = json.loads(result.stderr)["error"]
    assert error["code"] == "JOB_DIRECTORY_NOT_FOUND"


def test_cli_rejects_json_output_inside_source_job(completed_job_dir):
    source = completed_job_dir / "gpkg" / "facts.gpkg"
    before = _sha256(source)

    result = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            str(completed_job_dir),
            "--analyze",
            "--json-out",
            str(source),
        ],
        cwd=SCRIPT.parents[1],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )

    assert result.returncode == 2
    error = json.loads(result.stderr)["error"]
    assert error["code"] == "OUTPUT_PATH_INSIDE_JOB"
    assert _sha256(source) == before
    assert not (completed_job_dir / "design").exists()


def test_cli_reports_machine_readable_usage_error(tmp_path):
    result = subprocess.run(
        [sys.executable, str(SCRIPT), str(tmp_path / "missing")],
        cwd=SCRIPT.parents[1],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )

    assert result.returncode == 2
    error = json.loads(result.stderr)["error"]
    assert error["code"] == "INVALID_ARGUMENT"
