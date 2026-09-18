"""Read PushPK project trees without rewriting their native GIS schema."""

from __future__ import annotations

from hashlib import sha256
import json
import os
from pathlib import Path
from typing import Any

from .adapter import ReviewAdapterError, _read_layers
from .catalog import RuleCatalog
from .models import ReviewDataset


class PushPkAdapterError(ReviewAdapterError):
    pass


def _is_link(path: Path) -> bool:
    checker = getattr(path, "is_junction", None)
    return path.is_symlink() or bool(checker and checker())


def _safe_child(root: Path, reference: str, *, code: str) -> Path:
    relative = Path(str(reference))
    if relative.is_absolute() or ".." in relative.parts:
        raise PushPkAdapterError(code, "path must remain inside the PushPK root")
    candidate = root / relative
    current = candidate
    while current != root:
        if current.exists() and _is_link(current):
            raise PushPkAdapterError(code, "path contains a link")
        current = current.parent
    try:
        resolved = candidate.resolve(strict=False)
        resolved.relative_to(root)
    except (OSError, ValueError) as exc:
        raise PushPkAdapterError(code, "path escapes the PushPK root") from exc
    if resolved.exists() and _is_link(resolved):
        raise PushPkAdapterError(code, "path is a link")
    return resolved


def _json_file(path: Path, code: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise PushPkAdapterError(code, f"invalid JSON: {path.name}") from exc
    if not isinstance(value, dict):
        raise PushPkAdapterError(code, "manifest root must be an object")
    return value


def _tree_digest(root: Path) -> str:
    digest = sha256()
    for path in sorted(root.rglob("*"), key=lambda item: item.relative_to(root).as_posix()):
        if _is_link(path):
            raise PushPkAdapterError("PUSHPK_LINK_FORBIDDEN", "project contains a link")
        if not path.is_file():
            continue
        digest.update(path.relative_to(root).as_posix().encode("utf-8"))
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
    return digest.hexdigest().upper()


def _load_attachments(root: Path, catalog: RuleCatalog) -> list[dict[str, Any]]:
    name = str(catalog.settings.get("attachment_manifest") or "").strip()
    if not name:
        return []
    path = root / name
    if not path.is_file():
        return []
    payload = _json_file(path, "ATTACHMENT_MANIFEST_INVALID")
    if set(payload) != {"schema_version", "attachments"} or not isinstance(payload["attachments"], list):
        raise PushPkAdapterError("ATTACHMENT_MANIFEST_INVALID", "unsupported schema")
    supported = {str(item).lower() for item in catalog.settings.get("supported_attachment_extensions", ())}
    result = []
    for raw in payload["attachments"]:
        if not isinstance(raw, dict) or set(raw) != {"object_type", "object_id", "path"}:
            raise PushPkAdapterError("ATTACHMENT_MANIFEST_INVALID", "invalid attachment record")
        relative = str(raw["path"]).strip()
        target = _safe_child(root, relative, code="ATTACHMENT_PATH_ESCAPE")
        exists = target.is_file()
        result.append({
            "object_type": str(raw["object_type"]).strip(),
            "object_id": str(raw["object_id"]).strip(),
            "path": target.relative_to(root).as_posix(),
            "exists": exists,
            "extension_supported": target.suffix.lower() in supported,
            "sha256": sha256(target.read_bytes()).hexdigest().upper() if exists else None,
        })
    return result


def _load_inventory(root: Path, catalog: RuleCatalog) -> list[dict[str, str]]:
    name = str(catalog.settings.get("inventory_manifest") or "").strip()
    if not name or not (root / name).is_file():
        return []
    payload = _json_file(root / name, "INVENTORY_MANIFEST_INVALID")
    if set(payload) != {"schema_version", "items"} or not isinstance(payload["items"], list):
        raise PushPkAdapterError("INVENTORY_MANIFEST_INVALID", "unsupported schema")
    result = []
    for item in payload["items"]:
        if not isinstance(item, dict) or set(item) != {"object_type", "object_id"}:
            raise PushPkAdapterError("INVENTORY_MANIFEST_INVALID", "invalid inventory record")
        result.append({"object_type": str(item["object_type"]).strip(), "object_id": str(item["object_id"]).strip()})
    return result


def load_pushpk_dataset(root: str | Path, catalog: RuleCatalog) -> ReviewDataset:
    base = Path(os.path.abspath(os.fspath(root)))
    if _is_link(base) or not base.is_dir():
        raise PushPkAdapterError("PUSHPK_ROOT_INVALID", "root must be a regular directory")
    base = base.resolve(strict=True)
    before = _tree_digest(base)
    projects = sorted(
        path for path in base.rglob("*")
        if path.is_file() and path.suffix.lower() in {".qgz", ".qgs"}
    )
    geopackages = sorted(path for path in base.rglob("*.gpkg") if path.is_file())
    if not geopackages:
        raise PushPkAdapterError("PUSHPK_GPKG_NOT_FOUND", "no GeoPackage was found")
    layers = {}
    crs_by_layer = {}
    gpkg_records = []
    for gpkg in geopackages:
        try:
            native_layers, native_crs = _read_layers(gpkg)
        except ReviewAdapterError as exc:
            raise PushPkAdapterError(exc.code, exc.message, **exc.context) from exc
        for native_name, frame in native_layers.items():
            key = native_name if native_name not in layers else f"{gpkg.stem}/{native_name}"
            layers[key] = frame
            crs_by_layer[key] = native_crs[native_name]
        gpkg_records.append({
            "path": gpkg.relative_to(base).as_posix(),
            "sha256": sha256(gpkg.read_bytes()).hexdigest().upper(),
            "layers": sorted(native_layers),
        })
    attachments = _load_attachments(base, catalog)
    inventory = _load_inventory(base, catalog)
    spatial_keys = []
    mapping_gaps = []
    mappings = catalog.settings.get("object_id_fields") or {}
    if not isinstance(mappings, dict):
        raise PushPkAdapterError("PUSHPK_PROFILE_INVALID", "object_id_fields must be a mapping")
    for layer, field in mappings.items():
        frame = layers.get(str(layer))
        if frame is None or str(field) not in frame.columns:
            mapping_gaps.append(f"{layer}.{field}")
            continue
        spatial_keys.extend({
            "object_type": str(layer), "object_id": str(value).strip()
        } for value in frame[str(field)] if str(value).strip())
    after = _tree_digest(base)
    if after != before:
        raise PushPkAdapterError("PUSHPK_SOURCE_CHANGED", "source changed during read")
    source = projects[0] if projects else geopackages[0]
    manifest = {
        "schema_version": "1.0",
        "source_kind": "PUSHPK",
        "qgis_projects": [item.relative_to(base).as_posix() for item in projects],
        "geopackages": gpkg_records,
        "attachments": attachments,
        "inventory_keys": inventory,
        "spatial_keys": sorted(spatial_keys, key=lambda item: (item["object_type"], item["object_id"])),
        "mapping_gaps": sorted(mapping_gaps),
    }
    return ReviewDataset(
        job_root=str(base),
        target_type="PUSHPK",
        profile=catalog.profile,
        input_version=f"PUSHPK-{before[:16]}",
        input_sha256=before,
        source_path=str(source),
        manifest=manifest,
        layers=layers,
        layer_counts={name: len(frame) for name, frame in layers.items()},
        crs_by_layer=crs_by_layer,
    )


__all__ = ["PushPkAdapterError", "load_pushpk_dataset"]
