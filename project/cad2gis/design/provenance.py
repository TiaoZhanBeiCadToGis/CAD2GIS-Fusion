"""Portable references and fixed source bindings for design derivatives."""

from __future__ import annotations

from pathlib import Path, PurePosixPath


def portable_manifest_reference(value: str | Path) -> str:
    """Return a task-relative logical reference without leaking a host path."""

    path = Path(value)
    if path.is_absolute():
        if path.parent.name.lower() == "design":
            return f"design/{path.name}"
        return path.name
    normalized = PurePosixPath(path.as_posix())
    if ".." in normalized.parts:
        return path.name
    return normalized.as_posix()


__all__ = ["portable_manifest_reference"]
