"""Locate the shared CAD2GIS engine without importing QGIS."""

from __future__ import annotations

import os
from pathlib import Path
import sys


class EngineNotFoundError(RuntimeError):
    pass


def prepare_engine_imports(explicit: str | None = None) -> Path:
    """Expose the shared core and its internal UI packages for every entry point."""
    root = resolve_engine_root(explicit)
    vendor = root / "vendor"
    if vendor.is_dir() and str(vendor) not in sys.path:
        sys.path.insert(0, str(vendor))
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    return root


def is_engine_root(path: Path) -> bool:
    return (
        path.is_dir()
        and (path / "cad2gis" / "pipeline.py").is_file()
        and (path / "services" / "worker_cli.py").is_file()
        and (path / "config" / "default_config.yaml").is_file()
    )


def resolve_engine_root(explicit: str | None = None) -> Path:
    candidates = []
    if explicit:
        try:
            resolved = Path(explicit).expanduser().resolve()
            valid = is_engine_root(resolved)
        except (OSError, ValueError):
            valid = False
        if not valid:
            raise EngineNotFoundError("指定的共享引擎不存在或不完整，请重新选择项目的 project 目录。")
        return resolved
    if os.environ.get("CAD2GIS_ENGINE_ROOT"):
        candidates.append(Path(os.environ["CAD2GIS_ENGINE_ROOT"]).expanduser())

    plugin_dir = Path(__file__).resolve().parent
    candidates.append(plugin_dir / "engine")
    candidates.extend(parent for parent in plugin_dir.parents)

    seen = set()
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except OSError:
            continue
        key = os.path.normcase(str(resolved))
        if key in seen:
            continue
        seen.add(key)
        if is_engine_root(resolved):
            return resolved
    raise EngineNotFoundError(
        "未找到 CAD2GIS 引擎。请选择包含 cad2gis/、config/、services/ 的目录，"
        "或设置 CAD2GIS_ENGINE_ROOT。"
    )


def restore_engine_root(saved: str | None) -> Path:
    """Recover an obsolete persisted location, keeping valid custom engines.

    Only settings restoration may fall back. An invalid path explicitly chosen
    in the open dialog must still fail validation instead of running another core.
    """
    if saved:
        try:
            return resolve_engine_root(saved)
        except EngineNotFoundError:
            pass
    return resolve_engine_root()
