"""Truthful discovery and health probes for the local FiberWeave runtime."""

from __future__ import annotations

import argparse
from enum import Enum
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any, Iterable


class RuntimeState(str, Enum):
    NOT_FOUND = "NOT_FOUND"
    DOWNLOADED = "DOWNLOADED"
    INSTALLED = "INSTALLED"
    READY = "READY"
    FAILED = "FAILED"
    NEEDS_USER_ACTION = "NEEDS_USER_ACTION"


def _component(
    state: RuntimeState,
    *,
    path: str | None = None,
    version: str | None = None,
    reason: str | None = None,
    **details: Any,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "state": state.value,
        "path": path,
        "version": version,
        "reason": reason,
    }
    result.update(details)
    return result


def _first_file(candidates: Iterable[Path | None]) -> Path | None:
    for candidate in candidates:
        if candidate is not None and candidate.is_file():
            return candidate.resolve()
    return None


def _which_path(name: str) -> Path | None:
    value = shutil.which(name)
    return Path(value).resolve() if value else None


def _public_path(path: Path | None, root: Path) -> str | None:
    if path is None:
        return None
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.name


def _program_files_matches(pattern: str) -> list[Path]:
    roots = {
        os.environ.get("ProgramFiles"),
        os.environ.get("ProgramFiles(x86)"),
        r"C:\Program Files",
        r"C:\Program Files (x86)",
    }
    matches: list[Path] = []
    for raw_root in roots:
        if raw_root:
            matches.extend(Path(raw_root).glob(pattern))
    return sorted((item.resolve() for item in matches if item.is_file()), reverse=True)


def _windows_drive_roots() -> list[Path]:
    if os.name != "nt":
        return []
    return [
        root
        for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
        if (root := Path(f"{letter}:/")).is_dir()
    ]


def _qgis_matches() -> list[Path]:
    matches = [
        *_program_files_matches(r"QGIS*\bin\qgis*-bin.exe"),
        *_program_files_matches(r"OSGeo4W*\bin\qgis*-bin.exe"),
    ]
    for root in _windows_drive_roots():
        matches.extend(root.glob("QGIS*/bin/qgis*-bin.exe"))
        matches.extend(root.glob("OSGeo4W*/bin/qgis*-bin.exe"))
    return sorted(
        {item.resolve() for item in matches if item.is_file()},
        reverse=True,
    )


def _per_user_oda_matches() -> list[Path]:
    local_app_data = os.environ.get("LOCALAPPDATA")
    if not local_app_data:
        return []
    root = Path(local_app_data) / "Programs" / "ODA"
    return sorted(
        (
            item.resolve()
            for item in root.glob("ODAFileConverter*/ODAFileConverter.exe")
            if item.is_file()
        ),
        reverse=True,
    )


def _run_version(path: Path, *args: str) -> tuple[bool, str | None, str | None]:
    try:
        completed = subprocess.run(
            [str(path), *args],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, None, type(exc).__name__
    output = (completed.stdout or completed.stderr or "").strip().splitlines()
    if completed.returncode != 0:
        return False, output[0][:200] if output else None, f"EXIT_{completed.returncode}"
    return True, output[0][:200] if output else None, None


def _discover_paths(root: Path) -> dict[str, Path | None]:
    explicit_qgis = os.environ.get("QGIS_BIN")
    explicit_oda = os.environ.get("ODA_CONVERTER")
    return {
        "python": _first_file(
            (
                root / "project" / ".venv" / "Scripts" / "python.exe",
                root / ".venv" / "Scripts" / "python.exe",
                Path(sys.executable),
            )
        ),
        "node": _which_path("node"),
        "pnpm": _which_path("pnpm.cmd") or _which_path("pnpm"),
        "ollama": _first_file(
            (
                root / "project" / "tools" / "ollama" / "ollama.exe",
                _which_path("ollama"),
            )
        ),
        "qgis": _first_file(
            (
                Path(explicit_qgis) if explicit_qgis else None,
                *_qgis_matches(),
            )
        ),
        "oda": _first_file(
            (
                Path(explicit_oda) if explicit_oda else None,
                *_per_user_oda_matches(),
                *_program_files_matches(r"ODA\**\ODAFileConverter.exe"),
                *_program_files_matches(r"ODAFileConverter*\ODAFileConverter.exe"),
            )
        ),
    }


def _discovered_component(path: Path | None, root: Path, *, local_download: bool = False) -> dict[str, Any]:
    if path is None:
        return _component(RuntimeState.NOT_FOUND, reason="EXECUTABLE_NOT_FOUND")
    state = RuntimeState.DOWNLOADED if local_download else RuntimeState.INSTALLED
    return _component(
        state,
        path=_public_path(path, root),
        reason="PROBE_REQUIRED",
    )


def _probe_command(component: dict[str, Any], path: Path | None, root: Path, *args: str) -> None:
    if path is None:
        return
    ok, version, reason = _run_version(path, *args)
    component.update(
        state=(RuntimeState.READY if ok else RuntimeState.FAILED).value,
        path=_public_path(path, root),
        version=version,
        reason=reason,
    )


def _probe_model(model: str) -> dict[str, Any]:
    try:
        from .local_models import chat_json, model_status

        status = model_status()
        installed = next(
            (item for item in status.get("models", ()) if item.get("id") == model), None
        )
        if not status.get("available"):
            return _component(RuntimeState.FAILED, reason="OLLAMA_UNAVAILABLE")
        if not installed or not installed.get("installed"):
            return _component(RuntimeState.NOT_FOUND, reason="MODEL_NOT_INSTALLED")
        response = chat_json(
            model,
            "Return only JSON matching the supplied schema.",
            'Return {"ready": true}.',
            timeout=180,
            schema={
                "type": "object",
                "additionalProperties": False,
                "required": ["ready"],
                "properties": {"ready": {"type": "boolean", "const": True}},
            },
        )
        parsed = json.loads(response)
        if parsed != {"ready": True}:
            raise ValueError("unexpected readiness payload")
        return _component(
            RuntimeState.READY,
            version=model,
            reason=None,
            digest=installed.get("digest"),
            actual_inference=True,
        )
    except Exception as exc:  # external runtime boundary
        return _component(
            RuntimeState.FAILED,
            reason=type(exc).__name__,
            actual_inference=False,
        )


def collect_runtime_status(
    repo_root: str | Path,
    model: str = "qwen3:4b",
    probe: bool = False,
) -> dict[str, Any]:
    root = Path(os.path.abspath(os.fspath(repo_root))).resolve()
    paths = _discover_paths(root)
    local_ollama = paths["ollama"] == (root / "project" / "tools" / "ollama" / "ollama.exe").resolve()
    components = {
        "python": _discovered_component(paths["python"], root),
        "node": _discovered_component(paths["node"], root),
        "pnpm": _discovered_component(paths["pnpm"], root),
        "ollama": _discovered_component(paths["ollama"], root, local_download=local_ollama),
        "model": _component(
            RuntimeState.INSTALLED if paths["ollama"] else RuntimeState.NOT_FOUND,
            reason="PROBE_REQUIRED" if paths["ollama"] else "OLLAMA_REQUIRED",
        ),
        "qgis": _discovered_component(paths["qgis"], root),
        "oda": _discovered_component(paths["oda"], root),
        "web": _component(
            RuntimeState.INSTALLED
            if (root / "web" / "node_modules").is_dir()
            else RuntimeState.NOT_FOUND,
            path="web",
            reason="PROBE_REQUIRED" if (root / "web" / "node_modules").is_dir() else "DEPENDENCIES_REQUIRED",
        ),
    }
    if probe:
        _probe_command(components["python"], paths["python"], root, "--version")
        _probe_command(components["node"], paths["node"], root, "--version")
        _probe_command(components["pnpm"], paths["pnpm"], root, "--version")
        _probe_command(components["ollama"], paths["ollama"], root, "--version")
        if paths["qgis"]:
            components["qgis"].update(state=RuntimeState.INSTALLED.value, reason="HOST_SMOKE_REQUIRED")
        if paths["oda"]:
            components["oda"].update(state=RuntimeState.INSTALLED.value, reason="DWG_SMOKE_REQUIRED")
        components["model"] = _probe_model(model)
        web_index = root / "web" / "dist" / "index.html"
        components["web"].update(
            state=(RuntimeState.READY if web_index.is_file() else RuntimeState.INSTALLED).value,
            reason=None if web_index.is_file() else "BUILD_REQUIRED",
        )
    ready = all(item["state"] == RuntimeState.READY.value for item in components.values())
    return {
        "schema_version": "1.0",
        "ready": ready,
        "probe_performed": bool(probe),
        "model": {"requested": model},
        "components": components,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, required=True)
    parser.add_argument("--model", default="qwen3:4b")
    parser.add_argument("--probe", action="store_true")
    args = parser.parse_args(argv)
    print(json.dumps(collect_runtime_status(args.repo_root, args.model, args.probe), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
