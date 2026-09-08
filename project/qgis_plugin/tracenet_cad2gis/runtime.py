"""Resolve the worker interpreter used by an embedded QGIS Python host."""

from __future__ import annotations

import os
from pathlib import Path
import sys


def default_worker_python(
    executable: str | None = None,
    environment: dict[str, str] | None = None,
) -> str:
    """Return a Python executable, never the QGIS GUI executable when known."""

    current = Path(executable or sys.executable).resolve()
    if current.name.lower() in {"python.exe", "python3.exe", "python"}:
        return str(current)

    env = environment if environment is not None else os.environ
    candidates = []
    if env.get("OSGEO4W_ROOT"):
        candidates.append(Path(env["OSGEO4W_ROOT"]) / "bin" / "python.exe")
    if env.get("PYTHONHOME"):
        candidates.append(Path(env["PYTHONHOME"]) / "python.exe")
    candidates.append(current.parent / "python.exe")
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate.resolve())
    return str(current)
