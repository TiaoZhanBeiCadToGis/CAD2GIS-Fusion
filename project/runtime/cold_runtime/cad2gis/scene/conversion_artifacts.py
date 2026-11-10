"""Pinned private conversion bundles, separate from the frozen converter wire API."""

import json
from pathlib import Path, PurePosixPath

from cad2gis.commands.adapters.survey import _sha

from .importers import require_static_database
from .package import _read_json
from .service import SceneError

MANIFEST = "conversion_bundle.json"


def relative_file(root, value):
    if not isinstance(value, str) or "\\" in value or ":" in value:
        raise SceneError("IMPORT_FAILED", reason="CONVERSION_PATH_UNSAFE")
    relative = PurePosixPath(value)
    if relative.is_absolute() or any(x in {"", ".", ".."} for x in value.split("/")):
        raise SceneError("IMPORT_FAILED", reason="CONVERSION_PATH_UNSAFE")
    target = root.joinpath(*relative.parts)
    cursor = target
    while cursor != root:
        if cursor.is_symlink():
            raise SceneError("IMPORT_FAILED", reason="CONVERSION_PATH_UNSAFE")
        cursor = cursor.parent
    if not target.resolve().is_relative_to(root.resolve()) or not target.is_file():
        raise SceneError("IMPORT_FAILED", reason="CONVERSION_FILE_MISSING")
    require_static_database(target)
    return target


def _files(root):
    paths = []
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise SceneError("IMPORT_FAILED", reason="CONVERSION_PATH_UNSAFE")
        if path.is_file() and path != root / MANIFEST:
            relative_file(root, path.relative_to(root).as_posix())
            paths.append(path)
    return paths


def freeze_artifacts(directory, metadata):
    root = Path(directory).resolve(strict=True)
    if (root / MANIFEST).exists():
        raise SceneError("IMPORT_FAILED", reason="CONVERSION_BUNDLE_EXISTS")
    value = {
        "bundle_version": "1.0",
        "metadata": metadata,
        "files": [
            {
                "path": path.relative_to(root).as_posix(),
                "sha256": _sha(path),
                "size_bytes": path.stat().st_size,
            }
            for path in _files(root)
        ],
    }
    (root / MANIFEST).write_text(
        json.dumps(
            value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False
        ),
        encoding="utf-8",
    )
    return verify_artifacts(root)


def verify_artifacts(directory):
    try:
        root = Path(directory).resolve(strict=True)
        manifest_path = relative_file(root, MANIFEST)
        value = _read_json(manifest_path)
        if value["bundle_version"] != "1.0" or not isinstance(value["metadata"], dict):
            raise ValueError("unsupported bundle")
        seen = set()
        for record in value["files"]:
            path = relative_file(root, record["path"])
            if record["path"] in seen or path == manifest_path:
                raise ValueError("duplicate artifact")
            seen.add(record["path"])
            if type(record["size_bytes"]) is not int or (
                path.stat().st_size != record["size_bytes"]
                or _sha(path) != record["sha256"]
            ):
                raise SceneError("IMPORT_FAILED", reason="CONVERSION_HASH_MISMATCH")
        if seen != {x.relative_to(root).as_posix() for x in _files(root)}:
            raise SceneError("IMPORT_FAILED", reason="CONVERSION_FILESET_MISMATCH")
        return value
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise SceneError("IMPORT_FAILED", reason="CONVERSION_BUNDLE_INVALID") from exc
