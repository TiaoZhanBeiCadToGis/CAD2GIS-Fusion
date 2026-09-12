from __future__ import annotations

import json
from pathlib import Path
import subprocess

import pytest

from cad2gis.runtime_status import RuntimeState, collect_runtime_status
from cad2gis import runtime_status as runtime_status_module


EXPECTED_COMPONENTS = {
    "python",
    "node",
    "pnpm",
    "ollama",
    "model",
    "qgis",
    "oda",
    "web",
}


def test_discovery_contract_is_complete_and_never_exposes_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "must-not-leak")

    state = collect_runtime_status(tmp_path, probe=False)

    assert state["schema_version"] == "1.0"
    assert state["model"]["requested"] == "qwen3:4b"
    assert set(state["components"]) == EXPECTED_COMPONENTS
    assert set(RuntimeState) == {
        RuntimeState.NOT_FOUND,
        RuntimeState.DOWNLOADED,
        RuntimeState.INSTALLED,
        RuntimeState.READY,
        RuntimeState.FAILED,
        RuntimeState.NEEDS_USER_ACTION,
    }
    assert "must-not-leak" not in json.dumps(state)


def test_discovery_mode_does_not_run_programs_or_write_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail_run(*_args, **_kwargs):
        raise AssertionError("discovery mode must not execute external programs")

    monkeypatch.setattr(subprocess, "run", fail_run)
    before = tuple(tmp_path.rglob("*"))

    state = collect_runtime_status(tmp_path, probe=False)

    assert tuple(tmp_path.rglob("*")) == before
    assert all(
        component["state"] in {"NOT_FOUND", "DOWNLOADED", "INSTALLED"}
        for component in state["components"].values()
    )


def test_repository_local_executables_are_reported_with_relative_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    executable = tmp_path / "project" / "tools" / "ollama" / "ollama.exe"
    executable.parent.mkdir(parents=True)
    executable.write_bytes(b"fixture")
    monkeypatch.setattr("shutil.which", lambda _name: None)

    state = collect_runtime_status(tmp_path, probe=False)

    assert state["components"]["ollama"] == {
        "state": "DOWNLOADED",
        "path": "project/tools/ollama/ollama.exe",
        "version": None,
        "reason": "PROBE_REQUIRED",
    }


def test_discovery_finds_ltr_qgis_on_a_non_system_drive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    qgis = tmp_path / "QGIS 3.44.13" / "bin" / "qgis-ltr-bin.exe"
    qgis.parent.mkdir(parents=True)
    qgis.write_bytes(b"fixture")
    monkeypatch.setattr(
        runtime_status_module, "_windows_drive_roots", lambda: [tmp_path]
    )

    state = collect_runtime_status(tmp_path / "repo", probe=False)

    assert state["components"]["qgis"]["state"] == "INSTALLED"
    assert state["components"]["qgis"]["path"] == "qgis-ltr-bin.exe"


def test_discovery_finds_per_user_oda_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    oda = (
        tmp_path / "Programs" / "ODA" / "ODAFileConverter 27.1.0"
        / "ODAFileConverter.exe"
    )
    oda.parent.mkdir(parents=True)
    oda.write_bytes(b"fixture")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))

    state = collect_runtime_status(tmp_path / "repo", probe=False)

    assert state["components"]["oda"]["state"] == "INSTALLED"
    assert state["components"]["oda"]["path"] == "ODAFileConverter.exe"
