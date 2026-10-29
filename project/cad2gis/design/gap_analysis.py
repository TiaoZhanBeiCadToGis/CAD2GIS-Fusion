"""Read-only engineering-gap analysis over a frozen eight-layer delivery."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
from typing import Any

import pandas as pd
import yaml

from .crs_evidence import spatial_status_for
from .gaps import EngineeringGap, GapInventory, GapKind, GapSeverity
from .input_package import DesignInputPackage
from .models import SpatialStatus


PROFILE_SCHEMA_VERSION = "1.0"
_BASE_PROFILE = Path(__file__).resolve().parents[2] / "config" / "design_profiles" / "base.yaml"


class GapAnalysisError(ValueError):
    """Invalid design profile or frozen fact structure."""

    def __init__(self, code: str, message: str = "", **context: Any) -> None:
        self.code = code
        self.message = message or code
        self.context = dict(context)
        super().__init__(f"{code}: {self.message}")


def _text(value: Any) -> str:
    if value is None:
        return ""
    try:
        if not isinstance(value, (list, tuple, dict, set)) and pd.isna(value):
            return ""
    except (TypeError, ValueError):
        pass
    return str(value).strip()


def _upper(value: Any) -> str:
    return _text(value).upper().replace(" ", "_").replace("-", "_")


def _read_yaml(path: Path) -> dict[str, Any]:
    try:
        payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise GapAnalysisError("PROFILE_NOT_FOUND", str(path)) from exc
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise GapAnalysisError("PROFILE_READ_ERROR", str(path)) from exc
    if not isinstance(payload, dict):
        raise GapAnalysisError("INVALID_PROFILE", "profile root must be a mapping")
    return payload


def _deep_merge(base: Mapping[str, Any], overlay: Mapping[str, Any]) -> dict[str, Any]:
    merged = deepcopy(dict(base))
    for key, value in overlay.items():
        if isinstance(value, Mapping) and isinstance(merged.get(key), Mapping):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = deepcopy(value)
    return merged


def _string_list(value: Any, name: str, *, allow_empty: bool = False) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(item, str) and item.strip() for item in value):
        raise GapAnalysisError("INVALID_PROFILE", f"{name} must be a list of strings")
    normalized = [item.strip() for item in value]
    if not allow_empty and not normalized:
        raise GapAnalysisError("INVALID_PROFILE", f"{name} must not be empty")
    if len(normalized) != len(set(normalized)):
        raise GapAnalysisError("INVALID_PROFILE", f"{name} contains duplicates")
    return normalized


def _validate_profile(profile: dict[str, Any]) -> dict[str, Any]:
    if str(profile.get("schema_version")) != PROFILE_SCHEMA_VERSION:
        raise GapAnalysisError(
            "INVALID_PROFILE", f"unsupported schema_version: {profile.get('schema_version')!r}"
        )
    for field in ("name", "rule_version"):
        if not isinstance(profile.get(field), str) or not profile[field].strip():
            raise GapAnalysisError("INVALID_PROFILE", f"{field} must be a non-empty string")
    suspect = profile.get("suspect_cable")
    drop = profile.get("drop_connection")
    if not isinstance(suspect, dict) or not isinstance(drop, dict):
        raise GapAnalysisError(
            "INVALID_PROFILE", "suspect_cable and drop_connection must be mappings"
        )
    suspect["required_fields"] = _string_list(
        suspect.get("required_fields"), "suspect_cable.required_fields"
    )
    statuses = suspect.get("status_values")
    if not isinstance(statuses, dict) or not statuses:
        raise GapAnalysisError("INVALID_PROFILE", "suspect_cable.status_values must be a mapping")
    suspect["status_values"] = {
        str(field): _string_list(values, f"suspect_cable.status_values.{field}")
        for field, values in statuses.items()
    }
    suspect["semantic_review_tokens"] = _string_list(
        suspect.get("semantic_review_tokens"), "suspect_cable.semantic_review_tokens"
    )
    for field in (
        "drop_cable_types", "endpoint_fields", "service_reference_fields",
        "service_status_fields", "accepted_service_statuses",
    ):
        drop[field] = _string_list(drop.get(field), f"drop_connection.{field}")
    if not isinstance(drop.get("cable_type_field"), str) or not drop["cable_type_field"].strip():
        raise GapAnalysisError(
            "INVALID_PROFILE", "drop_connection.cable_type_field must be a string"
        )
    premise_mode = drop.get("required_premise_mode")
    if premise_mode is not None:
        if not isinstance(premise_mode, dict):
            raise GapAnalysisError(
                "INVALID_PROFILE", "drop_connection.required_premise_mode must be a mapping"
            )
        if not isinstance(premise_mode.get("field"), str) or not premise_mode["field"].strip():
            raise GapAnalysisError(
                "INVALID_PROFILE", "required_premise_mode.field must be a string"
            )
        premise_mode["allowed_values"] = _string_list(
            premise_mode.get("allowed_values"),
            "drop_connection.required_premise_mode.allowed_values",
        )

    carrier = profile.get("carrier")
    if not isinstance(carrier, dict):
        raise GapAnalysisError("INVALID_PROFILE", "carrier must be a mapping")
    for field in (
        "allowed_types",
        "allowed_source_subtypes",
        "type_fields",
        "source_subtype_fields",
        "topology_status_fields",
        "accepted_topology_statuses",
        "semantic_status_fields",
        "accepted_semantic_statuses",
        "ptech_status_fields",
        "accepted_ptech_statuses",
        "ptech_infrastructure_reference_fields",
        "infrastructure_endpoint_fields",
        "boite_support_reference_fields",
    ):
        carrier[field] = _string_list(
            carrier.get(field),
            f"carrier.{field}",
            allow_empty=field in {"allowed_types", "allowed_source_subtypes"},
        )
    for field, default in (
        ("require_source_subtype", False),
        ("require_topology_evidence", True),
        ("allow_geometry_fallback", False),
    ):
        value = carrier.get(field, default)
        if not isinstance(value, bool):
            raise GapAnalysisError("INVALID_PROFILE", f"carrier.{field} must be boolean")
        carrier[field] = value
    fallback = carrier.get("boite_attachment_fallback_m", 0.0)
    if (
        isinstance(fallback, bool)
        or not isinstance(fallback, (int, float))
        or not math.isfinite(fallback)
        or fallback < 0
    ):
        raise GapAnalysisError(
            "INVALID_PROFILE",
            "carrier.boite_attachment_fallback_m must be finite non-negative metres",
        )
    carrier["boite_attachment_fallback_m"] = float(fallback)

    capacity = profile.get("capacity")
    if not isinstance(capacity, dict):
        raise GapAnalysisError("INVALID_PROFILE", "capacity must be a mapping")
    capacity["available_port_fields"] = _string_list(
        capacity.get("available_port_fields"), "capacity.available_port_fields"
    )

    optimization = profile.get("optimization")
    if not isinstance(optimization, dict):
        raise GapAnalysisError("INVALID_PROFILE", "optimization must be a mapping")
    for field in ("detour_ratio_threshold", "overlap_ratio_threshold"):
        value = optimization.get(field)
        if value is not None and (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(float(value))
            or value <= 0
        ):
            raise GapAnalysisError(
                "INVALID_PROFILE", f"optimization.{field} must be positive or null"
            )
        optimization[field] = None if value is None else float(value)

    source_scope = profile.get("source_scope")
    if source_scope is not None:
        if not isinstance(source_scope, dict):
            raise GapAnalysisError("INVALID_PROFILE", "source_scope must be a mapping")
        digest = str(source_scope.get("reviewed_drawing_sha256") or "").strip().upper()
        if len(digest) != 64 or any(character not in "0123456789ABCDEF" for character in digest):
            raise GapAnalysisError(
                "INVALID_PROFILE", "source_scope.reviewed_drawing_sha256 is invalid"
            )
        if source_scope.get("review_status") != "REVIEWED_FOR_DESIGN":
            raise GapAnalysisError(
                "INVALID_PROFILE", "source_scope.review_status must be REVIEWED_FOR_DESIGN"
            )
        source_scope["reviewed_decisions"] = _string_list(
            source_scope.get("reviewed_decisions"),
            "source_scope.reviewed_decisions",
        )
        source_scope["reviewed_drawing_sha256"] = digest
    return profile


def design_profile_digest(profile: Mapping[str, Any]) -> str:
    """Hash a fully normalized effective profile, including drawing scope."""

    if not isinstance(profile, Mapping):
        raise GapAnalysisError("INVALID_PROFILE", "profile must be a mapping")
    normalized = _validate_profile(deepcopy(dict(profile)))
    encoded = json.dumps(
        normalized,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest().upper()


def load_design_profile(path: str | Path | None = None) -> dict[str, Any]:
    """Load the generic profile and optionally overlay a drawing-scoped file."""

    base = _read_yaml(_BASE_PROFILE)
    merged = base if path is None else _deep_merge(base, _read_yaml(Path(path)))
    return _validate_profile(merged)


def _fact_id(layer: str, row: Mapping[str, Any]) -> str:
    identity = _text(row.get("CODE")) or _text(row.get("HANDLE"))
    if not identity:
        raise GapAnalysisError(
            "FACT_ID_MISSING", f"{layer} object has neither CODE nor HANDLE", layer=layer
        )
    return f"{layer}:{identity}"


def _spatial_status(package: DesignInputPackage) -> SpatialStatus:
    return spatial_status_for(package)


def _source_gpkg_digest(package: DesignInputPackage) -> str:
    matches = [item.sha256 for item in package.manifest.files if item.role == "GPKG"]
    return matches[0] if len(matches) == 1 else ""


def _suspect_cable_gaps(
    package: DesignInputPackage,
    profile: Mapping[str, Any],
) -> list[EngineeringGap]:
    frame = package.layers["CABLE"]
    config = profile["suspect_cable"]
    status_values = {
        field: {_upper(value) for value in values}
        for field, values in config["status_values"].items()
    }
    review_tokens = tuple(_upper(value) for value in config["semantic_review_tokens"])
    gaps: list[EngineeringGap] = []
    rows = sorted(
        (row.to_dict() for _, row in frame.iterrows()),
        key=lambda row: _fact_id("CABLE", row),
    )
    for row in rows:
        cable_id = _fact_id("CABLE", row)
        evidence: list[dict[str, Any]] = []
        observed_statuses: dict[str, str] = {}
        missing_fields = [field for field in config["required_fields"] if not _text(row.get(field))]
        for field in missing_fields:
            evidence.append({"source": cable_id, "field": field, "value": None,
                             "reason": "STRICT_FIELD_MISSING"})
        for field, suspect_values in status_values.items():
            observed = _upper(row.get(field))
            if observed and observed in suspect_values:
                original = _text(row.get(field))
                observed_statuses[field] = original
                evidence.append({"source": cable_id, "field": field, "value": original,
                                 "reason": "EXPLICIT_REVIEW_STATUS"})
        semantic_status = _upper(row.get("SEMANTIC_STATUS"))
        if semantic_status and any(token in semantic_status for token in review_tokens):
            observed_statuses["SEMANTIC_STATUS"] = _text(row.get("SEMANTIC_STATUS"))
            evidence.append({"source": cable_id, "field": "SEMANTIC_STATUS",
                             "value": _text(row.get("SEMANTIC_STATUS")),
                             "reason": "SEMANTIC_REVIEW_STATUS"})
        geometry = row.get("geometry")
        geometry_issue = ""
        if geometry is None or geometry.is_empty:
            geometry_issue = "EMPTY_GEOMETRY"
        elif not geometry.is_valid:
            geometry_issue = "INVALID_GEOMETRY"
        elif float(geometry.length) <= 0.0:
            geometry_issue = "ZERO_LENGTH_GEOMETRY"
        if geometry_issue:
            evidence.append({"source": cable_id, "field": "geometry", "value": geometry_issue,
                             "reason": geometry_issue})
        if not evidence:
            continue
        blocking = [f"CABLE_FIELD:{field}" for field in missing_fields]
        if geometry_issue:
            blocking.append("VALID_CABLE_GEOMETRY")
        gaps.append(EngineeringGap.create(
            input_version=package.manifest.conversion_run_id,
            kind=GapKind.SUSPECT_CABLE,
            severity=GapSeverity.REVIEW,
            layer="CABLE",
            object_ids=[cable_id],
            rule_id="SUSPECT_CABLE_EVIDENCE_V1",
            summary="Cable has explicit indicators requiring engineering review.",
            evidence=evidence,
            allowed_actions=["CONFIRMED_VALID", "EXCLUDED", "NEEDS_INFORMATION"],
            blocking_inputs=blocking,
            metrics={
                "observed_statuses": observed_statuses,
                "missing_fields": missing_fields,
                "geometry_issue": geometry_issue or None,
            },
        ))
    return gaps


def _code_index(frame, layer: str) -> dict[str, list[dict[str, Any]]]:
    result: defaultdict[str, list[dict[str, Any]]] = defaultdict(list)
    for _, item in frame.iterrows():
        row = item.to_dict()
        code = _text(row.get("CODE"))
        if code:
            result[code].append(row)
        else:
            _fact_id(layer, row)
    return dict(result)


def _aliases(row: Mapping[str, Any]) -> frozenset[str]:
    return frozenset(value for value in (_text(row.get("CODE")), _text(row.get("HANDLE"))) if value)


def _explicit_drop_count(
    cable_rows: Sequence[Mapping[str, Any]],
    premise: Mapping[str, Any],
    boite: Mapping[str, Any],
    config: Mapping[str, Any],
) -> int:
    drop_types = {_upper(item) for item in config["drop_cable_types"]}
    type_field = config["cable_type_field"]
    endpoint_fields = config["endpoint_fields"]
    premise_aliases = _aliases(premise)
    boite_aliases = _aliases(boite)
    count = 0
    for cable in cable_rows:
        if _upper(cable.get(type_field)) not in drop_types:
            continue
        endpoints = {_text(cable.get(field)) for field in endpoint_fields}
        endpoints.discard("")
        if endpoints & premise_aliases and endpoints & boite_aliases:
            count += 1
    return count


def _first_value(row: Mapping[str, Any], fields: Sequence[str]) -> tuple[str, str]:
    for field in fields:
        value = _text(row.get(field))
        if value:
            return field, value
    return "", ""


def _premise_gaps(
    package: DesignInputPackage,
    profile: Mapping[str, Any],
    spatial_status: SpatialStatus,
) -> list[EngineeringGap]:
    config = profile["drop_connection"]
    boite_index = _code_index(package.layers["BOITE"], "BOITE")
    cable_rows = [item.to_dict() for _, item in package.layers["CABLE"].iterrows()]
    accepted_statuses = {_upper(value) for value in config["accepted_service_statuses"]}
    premises = sorted(
        (item.to_dict() for _, item in package.layers["IMB"].iterrows()),
        key=lambda row: _fact_id("IMB", row),
    )
    gaps: list[EngineeringGap] = []
    for premise in premises:
        premise_id = _fact_id("IMB", premise)
        service_field, service_code = _first_value(
            premise, config["service_reference_fields"]
        )
        status_field, service_status = _first_value(
            premise, config["service_status_fields"]
        )
        matching_boites = boite_index.get(service_code, []) if service_code else []
        blocker = ""
        if not service_code:
            blocker = "SERVICE_BOITE_REFERENCE"
        elif len(matching_boites) != 1:
            blocker = "SERVICE_BOITE_OBJECT" if not matching_boites else "UNIQUE_SERVICE_RELATION"
        elif not service_status or _upper(service_status) not in accepted_statuses:
            blocker = "UNIQUE_SERVICE_RELATION"
        if blocker:
            evidence = [{"source": premise_id, "field": service_field or "BPE_CODE",
                         "value": service_code or None, "reason": blocker}]
            if status_field:
                evidence.append({"source": premise_id, "field": status_field,
                                 "value": service_status, "reason": blocker})
            gaps.append(EngineeringGap.create(
                input_version=package.manifest.conversion_run_id,
                kind=GapKind.UNRESOLVED_SERVICE_RELATION,
                severity=GapSeverity.BLOCKING,
                layer="IMB",
                object_ids=[premise_id],
                rule_id="UNRESOLVED_SERVICE_RELATION_V1",
                summary="Premise service relation is missing or not uniquely evidenced.",
                evidence=evidence,
                allowed_actions=["NEEDS_INFORMATION"],
                blocking_inputs=[blocker],
                metrics={"service_boite_code": service_code or None,
                         "matching_boite_count": len(matching_boites)},
            ))
            continue
        boite = matching_boites[0]
        boite_id = _fact_id("BOITE", boite)
        drop_count = _explicit_drop_count(cable_rows, premise, boite, config)
        if drop_count:
            continue
        blocking = []
        if spatial_status is not SpatialStatus.GEOREFERENCED:
            blocking.append("CONFIRMED_OUTPUT_CRS")
        gaps.append(EngineeringGap.create(
            input_version=package.manifest.conversion_run_id,
            kind=GapKind.UNCONNECTED_PREMISE,
            severity=GapSeverity.WARNING,
            layer="IMB",
            object_ids=[premise_id, boite_id],
            rule_id="UNCONNECTED_PREMISE_V1",
            summary="Premise has a service BOITE but no explicit customer drop relation.",
            evidence=[
                {"source": premise_id, "field": service_field, "value": service_code,
                 "reason": "EXPLICIT_SERVICE_REFERENCE"},
                {"source": premise_id, "field": status_field, "value": service_status,
                 "reason": "SERVICE_RELATION_STATUS"},
                {"source": "CABLE", "field": config["cable_type_field"],
                 "value": list(config["drop_cable_types"]),
                 "reason": "NO_EXPLICIT_DROP_MATCH"},
            ],
            allowed_actions=["GENERATE_DROP", "NEEDS_INFORMATION"],
            blocking_inputs=blocking,
            metrics={"service_boite_code": service_code, "explicit_drop_count": 0},
        ))
    return gaps


def _crs_gap(
    package: DesignInputPackage,
    spatial_status: SpatialStatus,
) -> list[EngineeringGap]:
    if spatial_status is SpatialStatus.GEOREFERENCED:
        return []
    return [EngineeringGap.create(
        input_version=package.manifest.conversion_run_id,
        kind=GapKind.INPUT_EVIDENCE_GAP,
        severity=GapSeverity.BLOCKING,
        layer=None,
        object_ids=["INPUT:CRS"],
        rule_id="CONFIRMED_OUTPUT_CRS_V1",
        summary="Confirmed output CRS is required for engineering route geometry.",
        evidence=[{
            "source": "DESIGN_INPUT_MANIFEST",
            "field": "output_crs",
            "value": package.manifest.output_crs,
            "crs_status": package.manifest.crs_status,
        }],
        allowed_actions=["NEEDS_INFORMATION"],
        blocking_inputs=["CONFIRMED_OUTPUT_CRS"],
        metrics={"spatial_status": spatial_status.value},
    )]


def analyze_engineering_gaps(
    package: DesignInputPackage,
    profile: Mapping[str, Any] | None = None,
) -> GapInventory:
    """Return deterministic diagnostics without modifying any input frame."""

    if not isinstance(package, DesignInputPackage):
        raise TypeError("package must be a DesignInputPackage")
    effective = load_design_profile() if profile is None else _validate_profile(deepcopy(dict(profile)))
    missing_layers = sorted(set(("SITE", "BOITE", "PTECH", "IMB", "CABLE", "INFRASTRUCTURE", "ZPM", "ZNRO")) - set(package.layers))
    if missing_layers:
        raise GapAnalysisError("BUSINESS_LAYER_MISSING", str(missing_layers))
    spatial_status = _spatial_status(package)
    gaps = [
        *_suspect_cable_gaps(package, effective),
        *_premise_gaps(package, effective, spatial_status),
        *_crs_gap(package, spatial_status),
    ]
    return GapInventory.create(
        package.manifest.conversion_run_id,
        effective["rule_version"],
        effective["name"],
        spatial_status,
        gaps,
        source_gpkg_sha256=_source_gpkg_digest(package),
        profile_digest=design_profile_digest(effective),
    )


__all__ = [
    "PROFILE_SCHEMA_VERSION",
    "GapAnalysisError",
    "analyze_engineering_gaps",
    "design_profile_digest",
    "load_design_profile",
]
