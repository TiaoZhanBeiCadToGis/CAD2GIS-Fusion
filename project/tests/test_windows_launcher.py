from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
from urllib.request import urlopen

import pytest


REPO_ROOT = Path(__file__).resolve().parents[2]
LAUNCHER = REPO_ROOT / "web" / "open-fiberweave.ps1"


@pytest.mark.skipif(os.name != "nt", reason="Windows desktop launcher")
def test_launcher_validate_only_resolves_runtime_without_starting_server():
    result = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(LAUNCHER),
            "-ValidateOnly",
            "-Python",
            sys.executable,
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )

    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert Path(payload["repo_root"]).resolve() == REPO_ROOT
    assert Path(payload["python"]).resolve() == Path(sys.executable).resolve()
    assert Path(payload["start_script"]).resolve() == REPO_ROOT / "web" / "start-web.ps1"
    assert payload["url"] == "http://127.0.0.1:8000/"
    assert payload["model"] == "qwen3:4b"
    assert Path(payload["model_start_script"]).resolve() == (
        REPO_ROOT / "project" / "scripts" / "start-local-model.ps1"
    )
    assert payload["health_urls"] == [
        "http://127.0.0.1:11434/api/tags",
        "http://127.0.0.1:8000/health",
        "http://127.0.0.1:8000/models",
    ]


@pytest.mark.skipif(
    os.name != "nt" or not (REPO_ROOT / "web" / "node_modules").is_dir(),
    reason="Windows launcher integration requires installed frontend dependencies",
)
def test_launcher_starts_production_preview_without_opening_browser():
    runtime_dir = REPO_ROOT / "project" / "data" / "temp" / "web-runtime"
    runtime_dir.mkdir(parents=True, exist_ok=True)
    stale_error_log = runtime_dir / "launcher-error.log"
    stale_error_log.write_text("stale failure", encoding="utf-8")

    result = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(LAUNCHER),
            "-NoBrowser",
            "-Silent",
            "-SkipModelProbe",
            "-Python",
            sys.executable,
        ],
        cwd=REPO_ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=90,
        check=False,
    )

    assert result.returncode == 0
    with urlopen("http://127.0.0.1:8000/health", timeout=3) as response:
        health = json.loads(response.read().decode("utf-8"))
    assert health["service"] == "cad2gis"
    assert not stale_error_log.exists()
