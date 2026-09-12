from __future__ import annotations

import json
from pathlib import Path
import subprocess


REPO_ROOT = Path(__file__).resolve().parents[2]


def _run_script(name: str, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(REPO_ROOT / "project" / "scripts" / name),
            *arguments,
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )


def test_setup_check_only_returns_complete_action_plan_without_installing() -> None:
    before = tuple((REPO_ROOT / "project" / "tools").rglob("*"))

    result = _run_script("setup-local-runtime.ps1", "-CheckOnly")

    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["mode"] == "CHECK_ONLY"
    assert payload["requested_model"] == "qwen3:4b"
    assert set(payload["actions"]) == {
        "python", "web", "ollama", "model", "qgis", "oda"
    }
    assert payload["actions"]["qgis"]["package_id"] == "OSGeo.QGIS_LTR"
    assert payload["actions"]["oda"]["state"] in {"INSTALLED", "NEEDS_USER_ACTION"}
    assert payload["actions"]["oda"]["official_url"].startswith("https://www.opendesign.com/")
    assert tuple((REPO_ROOT / "project" / "tools").rglob("*")) == before


def test_local_model_check_only_reports_default_without_starting_service() -> None:
    result = _run_script("start-local-model.ps1", "-CheckOnly")

    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["mode"] == "CHECK_ONLY"
    assert payload["model"] == "qwen3:4b"
    assert payload["ollama_state"] in {"NOT_FOUND", "INSTALLED"}
    assert payload["model_state"] in {"NOT_FOUND", "INSTALLED"}
    if payload["model_state"] == "INSTALLED":
        assert payload["ollama_state"] == "INSTALLED"
        assert payload["model_digest"]
    assert payload["download_requested"] is False


def test_setup_rejects_ambiguous_no_action_invocation() -> None:
    result = _run_script("setup-local-runtime.ps1")

    assert result.returncode != 0
    assert "Choose -CheckOnly, -All, or at least one install switch" in result.stderr
