from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

from tests.ai_design.test_executor_workspace import _job
from tests.test_ai_design_api import _ApiPlanner
from cad2gis.ai_design.models import AiPlanningRun


class _FailedPlanner(_ApiPlanner):
    def plan(self, packet):
        return AiPlanningRun.create(
            status="FAILED",
            actual_model_inference=False,
            model="qwen3:4b",
            model_digest="fixture-model-digest",
            knowledge_index_digest="fixture-index-digest",
            intents=(),
            packet_id=packet.packet_id,
            prompt_version="fixture-api-v1",
            guardrail_errors=("AI_MODEL_ERROR:TimeoutError",),
        )


PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = PROJECT_ROOT / "scripts" / "run_full_ai_design.py"


def run_cli(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *arguments],
        cwd=PROJECT_ROOT,
        text=True,
        capture_output=True,
        check=False,
    )


def test_full_ai_cli_requires_job_local_input_and_external_summary(tmp_path) -> None:
    missing = tmp_path / "missing"

    result = run_cli("--job", str(missing), "--model", "qwen3:4b")

    assert result.returncode != 0
    assert json.loads(result.stdout)["code"] == "DESIGN_JOB_NOT_FOUND"
    assert str(tmp_path) not in result.stdout


def test_full_ai_cli_rejects_summary_inside_job(tmp_path) -> None:
    job = tmp_path / "job"
    job.mkdir()
    (job / "conversion_manifest.json").write_text("{}", encoding="utf-8")

    result = run_cli(
        "--job", str(job),
        "--gap-id", "GAP-EXPLICIT",
        "--summary", str(job / "summary.json"),
    )

    assert result.returncode != 0
    assert json.loads(result.stdout)["code"] == "SUMMARY_PATH_INSIDE_JOB"
    assert str(tmp_path) not in result.stdout


def test_full_ai_cli_plans_without_approval_or_publication(tmp_path, monkeypatch) -> None:
    from scripts import run_full_ai_design as cli

    workspace = _job(tmp_path)
    gap_id = next(
        item["gap_id"] for item in workspace.summary()["gaps"]
        if item["kind"] == "UNCONNECTED_PREMISE"
    )
    monkeypatch.setattr(cli, "AiPlanner", _ApiPlanner)
    monkeypatch.setattr(cli, "_model_digest", lambda _model: "fixture-model-digest")

    result = cli.run(
        workspace.root,
        [gap_id],
        "qwen3:4b",
        profile_path=workspace.profile_path,
    )

    assert result["ai_run"]["actual_model_inference"] is True
    assert result["source_integrity"]["unchanged"] is True
    assert result["authority"] == {
        "candidates_auto_approved": False,
        "design_version_created": False,
        "published": False,
    }
    assert not workspace.versions_dir.exists()


def test_full_ai_cli_fails_when_model_did_not_actually_infer(tmp_path, monkeypatch) -> None:
    from scripts import run_full_ai_design as cli

    workspace = _job(tmp_path)
    gap_id = next(item["gap_id"] for item in workspace.summary()["gaps"])
    monkeypatch.setattr(cli, "AiPlanner", _FailedPlanner)
    monkeypatch.setattr(cli, "_model_digest", lambda _model: "fixture-model-digest")

    with pytest.raises(cli.CliError, match="LOCAL_MODEL_INFERENCE_NOT_COMPLETED"):
        cli.run(
            workspace.root,
            [gap_id],
            "qwen3:4b",
            profile_path=workspace.profile_path,
        )
