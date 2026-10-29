"""Versioned public contract for CAD2GIS conversion artifacts.

The manifest is intentionally UI-neutral.  Website and QGIS plugin clients can
consume this additive JSON contract without importing pipeline internals.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from pathlib import Path, PurePosixPath
from typing import Any, Mapping

from .context import PipelineContext
from .network_postprocessor import BUSINESS_LAYER_BY_CODE
from .source_audit import audit_summary


CONTRACT_VERSION = "1.0"
BUSINESS_LAYERS = (
    "SITE", "BOITE", "PTECH", "IMB", "CABLE", "INFRASTRUCTURE", "ZPM", "ZNRO",
)
PUBLICATION_STATES = {"STAGING", "VALIDATED", "PUBLISHED", "REJECTED"}


def _source_sha256(path: Path) -> str | None:
    if not path.is_file():
        return None
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def _relative_artifacts(artifacts: Mapping[str, str | Path]) -> dict[str, str]:
    normalized: dict[str, str] = {}
    for name, raw_path in sorted(artifacts.items()):
        path = Path(raw_path)
        portable = PurePosixPath(str(raw_path).replace('\\', '/'))
        if path.is_absolute() or portable.is_absolute() or '..' in portable.parts or ':' in str(raw_path):
            raise ValueError(f"Public artifact path must be relative: {path}")
        normalized[str(name)] = portable.as_posix()
    return normalized


def _layer_counts(ctx: PipelineContext) -> dict[str, int]:
    counts = {name: 0 for name in BUSINESS_LAYERS}
    for feature in ctx.gis_features:
        if (feature.fixed_props or {}).get("DATA_ROLE") == "RELATION":
            continue
        layer = BUSINESS_LAYER_BY_CODE.get(str(feature.standard_code))
        if layer in counts:
            counts[layer] += 1
    return counts


def build_conversion_manifest(
    ctx: PipelineContext,
    artifacts: Mapping[str, str | Path],
    *,
    conversion_run_id: str | None = None,
    publication_status: str = "STAGING",
) -> dict[str, Any]:
    """Build one JSON-safe, additive converter contract."""

    status = str(publication_status).strip().upper()
    if status not in PUBLICATION_STATES:
        raise ValueError(f"Unsupported publication status: {publication_status}")
    source = Path(ctx.input_path)
    counts = _layer_counts(ctx)
    capabilities = (ctx.stats.get("capabilities") or {}).get("merged") or {}
    validation_items = list(ctx.stats.get("validation_items") or [])
    hard_errors = [
        item for item in validation_items
        if str(item.get("severity") or "").upper() == "ERROR"
    ]
    return {
        "contract_version": CONTRACT_VERSION,
        "conversion_run_id": conversion_run_id or uuid.uuid4().hex,
        "source": {
            "name": source.name,
            "sha256": _source_sha256(source),
        },
        "converter": {
            "engine": ctx.stats.get("engine"),
            "version": str(ctx.stats.get("converter_version") or "unversioned"),
            "rule_version": str(ctx.stats.get("rule_version") or "unversioned"),
            "semantic_profile": str(ctx.stats.get("semantic_profile") or ""),
            "reviewed_drawing_match": ctx.stats.get("reviewed_drawing_match"),
            "profile_resolution": ctx.stats.get("profile_resolution"),
        },
        "crs": {
            "source_epsg": ctx.source_epsg,
            "target_epsg": ctx.target_epsg,
        },
        "layer_counts": counts,
        "layer_absence_reasons": {
            name: "NO_FORMAL_FEATURES" for name, count in counts.items() if count == 0
        },
        "capabilities": capabilities,
        "strategy_plan": ctx.stats.get("strategy_plan") or {},
        "source_audit": audit_summary(ctx.stats.get("source_audit")),
        "artifacts": _relative_artifacts(artifacts),
        "quality_gate": {
            "passed": not hard_errors,
            "error_count": len(hard_errors),
            "validation_item_count": len(validation_items),
        },
        "unresolved": {
            "review_feature_count": len(ctx.review_features),
            "review_queue_count": len(ctx.stats.get("review_queue") or []),
        },
        "publication_status": status,
    }


def write_conversion_manifest(
    path: str | Path,
    payload: Mapping[str, Any],
) -> Path:
    """Write the manifest atomically enough for local delivery workflows."""

    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    temporary.write_text(
        json.dumps(dict(payload), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary.replace(destination)
    return destination
