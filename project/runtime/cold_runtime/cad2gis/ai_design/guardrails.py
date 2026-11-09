"""Hard validation boundary between model text and deterministic geometry."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from .models import DesignIntent, EvidencePacket


_MODEL_KEYS = {
    "task_kind", "target_refs", "anchor_refs", "via_refs", "route_policy",
    "proposed_actions", "assumptions", "blocking_inputs", "standard_refs",
    "evidence_refs", "rationale", "expected_benefits", "risks", "alternative_rank",
}
_GEOMETRY_KEYS = {"coordinates", "coordinate", "geometry", "wkt", "wkb", "geojson"}
_FORMAL_CODE_KEYS = {"code", "formal_code", "business_code", "proposed_code"}


class AiGuardrailError(ValueError):
    def __init__(self, code: str, message: str = "") -> None:
        self.code = code
        super().__init__(f"{code}: {message or code}")


def _walk(value: Any):
    if isinstance(value, Mapping):
        for key, item in value.items():
            yield str(key), item
            yield from _walk(item)
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        for item in value:
            yield from _walk(item)


def _known_evidence_refs(packet: EvidencePacket) -> set[str]:
    result = set(packet.selected_gap_ids) | set(packet.fact_refs) | set(packet.standard_chunk_ids)
    for collection, key in (
        (packet.network_paths, "path_id"),
        (packet.review_findings, "finding_id"),
        (packet.user_decisions, "decision_id"),
    ):
        result.update(str(item[key]) for item in collection if item.get(key))
    return result


def _numeric_values_by_ref(packet: EvidencePacket) -> dict[str, set[int | float]]:
    result: dict[str, set[int | float]] = {}
    for fact in packet.fact_objects:
        values: set[int | float] = set()
        for _key, value in _walk(fact.get("attributes", {})):
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                values.add(value)
        result[str(fact["object_ref"])] = values
    return result


def validate_design_intent(record: Mapping[str, Any], packet: EvidencePacket) -> DesignIntent:
    if not isinstance(record, Mapping) or set(record) != _MODEL_KEYS:
        raise AiGuardrailError("AI_SCHEMA_INVALID", "model record keys do not match the contract")

    known = _known_evidence_refs(packet)
    standard_ids = set(packet.standard_chunk_ids)
    for field in ("target_refs", "anchor_refs", "via_refs", "evidence_refs"):
        values = record.get(field)
        if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
            raise AiGuardrailError("AI_SCHEMA_INVALID", f"{field} must be a list")
        allowed = set(packet.fact_refs) if field in {"target_refs", "anchor_refs", "via_refs"} else known
        unknown = sorted({str(item) for item in values} - allowed)
        if unknown:
            raise AiGuardrailError("AI_REFERENCE_INVALID", f"unknown {field}: {unknown}")
    unknown_standard = sorted(set(record.get("standard_refs", ())) - standard_ids)
    if unknown_standard:
        raise AiGuardrailError("AI_STANDARD_REFERENCE_INVALID", str(unknown_standard))
    selected = [f for f in packet.fact_objects if f.get("selected_gap_ids")]
    kinds = {k for f in selected for k in f.get("selected_gap_kinds", ())}
    if kinds == {"UNCONNECTED_PREMISE"}:
        targets = {f["object_ref"] for f in selected if f["layer"] == "IMB"}
        anchors = {f["object_ref"] for f in selected if f["layer"] == "BOITE"}
        if record["task_kind"] != "PREMISE_CONNECTION" or not set(record["target_refs"]) <= targets or not set(record["anchor_refs"]) <= anchors:
            raise AiGuardrailError("AI_TASK_SCOPE_MISMATCH", "selected premise and service anchor required")
    elif kinds == {"SUSPECT_CABLE"}:
        targets = {f["object_ref"] for f in selected if f["layer"] == "CABLE"}
        if record["task_kind"] not in {"CABLE_REPAIR", "ROUTE_OPTIMIZATION"} or not set(record["target_refs"]) <= targets:
            raise AiGuardrailError("AI_TASK_SCOPE_MISMATCH", "selected cable required")

    for key, _value in _walk(record.get("proposed_actions")):
        normalized = key.lower()
        if normalized in _GEOMETRY_KEYS or normalized.endswith("_coordinates"):
            raise AiGuardrailError("AI_GEOMETRY_FORBIDDEN", key)
        if normalized in _FORMAL_CODE_KEYS or normalized.endswith("_formal_code"):
            raise AiGuardrailError("AI_FORMAL_CODE_FORBIDDEN", key)

    numeric_by_ref = _numeric_values_by_ref(packet)
    actions = record.get("proposed_actions")
    if isinstance(actions, (str, bytes)) or not isinstance(actions, Sequence) or not actions:
        raise AiGuardrailError("AI_SCHEMA_INVALID", "proposed_actions must be a non-empty list")
    for action in actions:
        if not isinstance(action, Mapping):
            raise AiGuardrailError("AI_SCHEMA_INVALID", "proposed action must be an object")
        source_ref = str(action.get("source_ref") or "")
        if source_ref and source_ref not in packet.fact_refs:
            raise AiGuardrailError("AI_REFERENCE_INVALID", f"unknown action source_ref: {source_ref}")
        allowed_numbers = numeric_by_ref.get(source_ref, set())
        for key, value in _walk(action):
            if isinstance(value, (int, float)) and not isinstance(value, bool) and value not in allowed_numbers:
                raise AiGuardrailError("AI_NUMBER_UNPROVEN", f"{key}={value}")

    try:
        return DesignIntent.from_model_record(record)
    except (KeyError, TypeError, ValueError) as exc:
        raise AiGuardrailError("AI_SCHEMA_INVALID", str(exc)) from exc


__all__ = ["AiGuardrailError", "validate_design_intent"]
