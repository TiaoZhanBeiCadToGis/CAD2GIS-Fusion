"""Read-only adapters from task artifacts to detached review datasets."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
from typing import Any, Mapping

import geopandas as gpd
import pyogrio

from .catalog import RuleCatalog
from .models import ReviewDataset


BUSINESS_LAYERS = (
    "SITE", "BOITE", "PTECH", "IMB", "CABLE", "INFRASTRUCTURE", "ZPM", "ZNRO"
)
_VERSION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


class ReviewAdapterError(RuntimeError):
    def __init__(self, code: str, message: str, **context: Any) -> None:
        self.code = code
        self.message = message
        self.context = dict(context)
        super().__init__(f"{code}: {message}")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def _load_json(path: Path, *, code: str) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ReviewAdapterError(code, f"file does not exist: {path.name}") from exc
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ReviewAdapterError(code, f"file is not valid UTF-8 JSON: {path.name}") from exc
    if not isinstance(payload, dict):
        raise ReviewAdapterError(code, f"JSON root must be an object: {path.name}")
    return payload


def _is_link(path: Path) -> bool:
    if path.is_symlink():
        return True
    checker = getattr(path, "is_junction", None)
    return bool(checker and checker())


def _safe_child(root: Path, reference: str, *, code: str) -> Path:
    raw = Path(str(reference))
    if raw.is_absolute() or ".." in raw.parts:
        raise ReviewAdapterError(code, "artifact must be a task-relative path")
    root = Path(os.path.abspath(root)).resolve(strict=True)
    candidate = Path(os.path.abspath(root / raw))
    current = candidate
    while current != root:
        if current.exists() and _is_link(current):
            raise ReviewAdapterError(code, "artifact path contains a link")
        current = current.parent
    try:
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(root)
    except (OSError, ValueError) as exc:
        raise ReviewAdapterError(code, "artifact resolves outside the task directory") from exc
    if _is_link(resolved):
        raise ReviewAdapterError(code, "artifact is a link")
    return resolved


def _read_layers(path: Path) -> tuple[dict[str, gpd.GeoDataFrame], dict[str, str | None]]:
    try:
        layer_index = pyogrio.list_layers(path)
    except Exception as exc:
        raise ReviewAdapterError("GPKG_READ_ERROR", str(exc)) from exc
    layers: dict[str, gpd.GeoDataFrame] = {}
    crs_by_layer: dict[str, str | None] = {}
    for raw_name, geometry_type in layer_index:
        name = str(raw_name)
        try:
            if geometry_type is None:
                frame = pyogrio.read_dataframe(path, layer=name, read_geometry=False)
                frame = gpd.GeoDataFrame(frame)
            else:
                frame = gpd.read_file(path, layer=name, engine="pyogrio")
        except Exception as exc:
            raise ReviewAdapterError(
                "GPKG_LAYER_READ_ERROR", f"cannot read layer {name}"
            ) from exc
        layers[name] = frame.copy(deep=True)
        if geometry_type is None:
            crs_by_layer[name] = None
        else:
            crs_by_layer[name] = frame.crs.to_string() if frame.crs is not None else None
    return layers, crs_by_layer


def _manifest_gpkg_reference(manifest: Mapping[str, Any]) -> str:
    artifacts = manifest.get("artifacts")
    if isinstance(artifacts, Mapping):
        value = artifacts.get("geopackage")
        if isinstance(value, str) and value.strip():
            return value.strip()
    value = manifest.get("primary_output")
    if isinstance(value, str) and value.strip():
        return value.strip()
    # Pipeline manifests enumerate artifacts as file_001, file_002, ... .
    # Accept only one declared business package; never choose a review overlay.
    if isinstance(artifacts, Mapping):
        candidates = {
            value.strip()
            for name, value in artifacts.items()
            if isinstance(value, str)
            and Path(value.strip()).suffix.lower() == ".gpkg"
            and not any(
                token in f"{name}/{value}".replace("\\", "/").lower()
                for token in ("audit", "review", "design/")
            )
        }
        if len(candidates) == 1:
            return next(iter(candidates))
        if len(candidates) > 1:
            raise ReviewAdapterError(
                "PRIMARY_GPKG_AMBIGUOUS", "manifest identifies multiple business GeoPackages"
            )
    raise ReviewAdapterError("PRIMARY_GPKG_MISSING", "manifest does not identify a GeoPackage")


def load_conversion_dataset(job_dir: str | Path, catalog: RuleCatalog) -> ReviewDataset:
    root = Path(os.path.abspath(os.fspath(job_dir))).resolve(strict=True)
    manifest = _load_json(root / "conversion_manifest.json", code="MANIFEST_INVALID")
    source = _safe_child(
        root, _manifest_gpkg_reference(manifest), code="ARTIFACT_PATH_ESCAPE"
    )
    digest = _sha256_file(source)
    recorded = manifest.get("files")
    if isinstance(recorded, Mapping):
        gpkg_record = recorded.get("geopackage")
        if isinstance(gpkg_record, Mapping) and gpkg_record.get("sha256"):
            if str(gpkg_record["sha256"]).upper() != digest:
                raise ReviewAdapterError("GPKG_HASH_MISMATCH", "GeoPackage hash differs from manifest")
    layers, crs_by_layer = _read_layers(source)
    input_version = str(manifest.get("conversion_run_id") or digest[:16]).strip()
    return ReviewDataset(
        job_root=str(root),
        target_type="CONVERSION",
        profile=catalog.profile,
        input_version=input_version,
        input_sha256=digest,
        source_path=str(source),
        manifest=dict(manifest),
        layers=layers,
        layer_counts={name: len(frame) for name, frame in layers.items()},
        crs_by_layer=crs_by_layer,
    )


def load_design_version_dataset(
    job_dir: str | Path, version_id: str, catalog: RuleCatalog
) -> ReviewDataset:
    version = str(version_id).strip()
    if not _VERSION_ID.fullmatch(version):
        raise ReviewAdapterError("VERSION_ID_INVALID", "version_id contains unsafe characters")
    root = Path(os.path.abspath(os.fspath(job_dir))).resolve(strict=True)
    version_root = _safe_child(
        root, f"design/versions/{version}", code="VERSION_PATH_ESCAPE"
    )
    if not version_root.is_dir():
        raise ReviewAdapterError("VERSION_NOT_FOUND", "design version does not exist")
    version_manifest = _load_json(
        version_root / "design_version_manifest.json", code="VERSION_MANIFEST_INVALID"
    )
    if str(version_manifest.get("version_id", "")) != version:
        raise ReviewAdapterError("VERSION_MANIFEST_INVALID", "version identity mismatch")
    source_dataset = load_conversion_dataset(root, catalog)
    proposed = _safe_child(
        version_root,
        "approved_candidates/proposed_design.gpkg",
        code="VERSION_PATH_ESCAPE",
    )
    proposal_layers, proposal_crs = _read_layers(proposed)
    layers = {name: frame.copy(deep=True) for name, frame in source_dataset.layers.items()}
    layers.update({name: frame.copy(deep=True) for name, frame in proposal_layers.items()})
    crs_by_layer = dict(source_dataset.crs_by_layer)
    crs_by_layer.update(proposal_crs)
    proposal_digest = _sha256_file(proposed)
    combined = hashlib.sha256(
        f"{source_dataset.input_sha256}:{proposal_digest}:{version}".encode("utf-8")
    ).hexdigest().upper()
    return ReviewDataset(
        job_root=str(root),
        target_type="DESIGN_VERSION",
        profile=catalog.profile,
        input_version=f"{source_dataset.input_version}:{version}",
        input_sha256=combined,
        source_path=str(source_dataset.source_path),
        manifest=dict(source_dataset.manifest),
        layers=layers,
        layer_counts={name: len(frame) for name, frame in layers.items()},
        crs_by_layer=crs_by_layer,
        design_version_id=version,
        design_manifest=dict(version_manifest),
    )
