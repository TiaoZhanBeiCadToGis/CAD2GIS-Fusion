"""Generate review-only customer-drop candidates from selected gap records."""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from .constraints import evaluate_structural_constraints
from .gaps import GapDecision, GapDecisionStatus, GapInventory, GapKind
from .input_package import DesignInputPackage
from .models import (
    CandidateKind,
    CandidateObject,
    ConstraintResult,
    ConstraintStatus,
    DesignMode,
    Scenario,
)
from .network_graph import EvidenceNetworkGraph, SupportedRoute


DROP_GENERATION_RULE = "CUSTOMER_DROP_SUPPORTED_ROUTE_V1"


class DropRoutingError(ValueError):
    """Selected gaps cannot be converted into a trustworthy drop scenario."""

    def __init__(self, code: str, message: str = "", **context: Any) -> None:
        self.code = code
        self.message = message or code
        self.context = dict(context)
        super().__init__(f"{code}: {self.message}")


@dataclass(frozen=True)
class _RootRoute:
    reachable: bool
    source_object_ids: tuple[str, ...] = ()
    qualified_gap_ids: tuple[str, ...] = ()


def _text(value: Any) -> str:
    if value is None:
        return ""
    try:
        if value != value:
            return ""
    except (TypeError, ValueError):
        pass
    return str(value).strip()


def _upper(value: Any) -> str:
    return _text(value).upper().replace(" ", "_").replace("-", "_")


def _fact_id(layer: str, row: Mapping[str, Any]) -> str:
    identity = _text(row.get("CODE")) or _text(row.get("HANDLE"))
    if not identity:
        raise DropRoutingError(
            "FACT_ID_MISSING", f"{layer} object has neither CODE nor HANDLE", layer=layer
        )
    return f"{layer}:{identity}"


def _rows(package: DesignInputPackage, layer: str) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for _, feature in package.layers[layer].iterrows():
        row = feature.to_dict()
        object_id = _fact_id(layer, row)
        if object_id in result:
            raise DropRoutingError(
                "FACT_ID_AMBIGUOUS", "fact identity is duplicated", object_id=object_id
            )
        result[object_id] = row
    return result


def _aliases(row: Mapping[str, Any]) -> tuple[str, ...]:
    return tuple(sorted({
        value for value in (_text(row.get("CODE")), _text(row.get("HANDLE"))) if value
    }))


def _alias_index(rows: Mapping[str, Mapping[str, Any]]) -> dict[str, tuple[str, ...]]:
    pending: defaultdict[str, list[str]] = defaultdict(list)
    for object_id, row in rows.items():
        for alias in _aliases(row):
            pending[alias].append(object_id)
    return {alias: tuple(sorted(values)) for alias, values in pending.items()}


def _canonical_digest(payload: Mapping[str, Any], prefix: str) -> str:
    encoded = json.dumps(
        dict(payload), ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return prefix + hashlib.sha256(encoded).hexdigest()[:20].upper()


def _decision_status(value: Any) -> GapDecisionStatus | None:
    if isinstance(value, GapDecision):
        return value.status
    if isinstance(value, GapDecisionStatus):
        return value
    if isinstance(value, Mapping):
        value = value.get("status")
    try:
        return GapDecisionStatus(value)
    except (TypeError, ValueError):
        return None


def _normalized_decisions(
    inventory: GapInventory, values: Mapping[str, Any] | None
) -> dict[str, GapDecisionStatus]:
    if values is None:
        return {}
    if not isinstance(values, Mapping):
        raise DropRoutingError("GAP_DECISIONS_INVALID", "gap_decisions must be a mapping")
    inventory_ids = {gap.gap_id for gap in inventory.gaps}
    normalized: dict[str, GapDecisionStatus] = {}
    for gap_id, value in values.items():
        if gap_id not in inventory_ids:
            raise DropRoutingError(
                "GAP_DECISIONS_INVALID", "decision references an unknown gap", gap_id=gap_id
            )
        status = _decision_status(value)
        if status is None or status is GapDecisionStatus.PENDING:
            raise DropRoutingError(
                "GAP_DECISIONS_INVALID", "decision status is unsupported", gap_id=gap_id
            )
        if isinstance(value, GapDecision) and (
            value.input_version != inventory.input_version
            or value.rule_version != inventory.rule_version
            or value.gap_id != gap_id
        ):
            raise DropRoutingError(
                "GAP_DECISIONS_INVALID", "decision is not pinned to this inventory",
                gap_id=gap_id,
            )
        normalized[str(gap_id)] = status
    return normalized


def _root_route(
    package: DesignInputPackage,
    inventory: GapInventory,
    boite_id: str,
    decisions: Mapping[str, GapDecisionStatus],
) -> _RootRoute:
    sites = _rows(package, "SITE")
    boites = _rows(package, "BOITE")
    cables = _rows(package, "CABLE")
    endpoint_index = _alias_index({**sites, **boites})
    suspect_by_cable: dict[str, str] = {}
    for gap in inventory.gaps:
        if gap.kind is not GapKind.SUSPECT_CABLE:
            continue
        for object_id in gap.object_ids:
            if object_id.startswith("CABLE:"):
                suspect_by_cable[object_id] = gap.gap_id

    adjacency: defaultdict[str, list[tuple[str, str, str | None]]] = defaultdict(list)
    for cable_id in sorted(cables):
        gap_id = suspect_by_cable.get(cable_id)
        if gap_id and decisions.get(gap_id) is not GapDecisionStatus.CONFIRMED_VALID:
            continue
        cable = cables[cable_id]
        origin = endpoint_index.get(_text(cable.get("ORIGINE")), ())
        target = endpoint_index.get(_text(cable.get("EXTREMITE")), ())
        if len(origin) != 1 or len(target) != 1 or origin[0] == target[0]:
            continue
        adjacency[origin[0]].append((target[0], cable_id, gap_id))
        adjacency[target[0]].append((origin[0], cable_id, gap_id))

    if boite_id not in boites:
        return _RootRoute(False)
    queue: list[tuple[int, tuple[str, ...], str, tuple[str, ...], tuple[str, ...]]] = [
        (0, (), boite_id, (boite_id,), ())
    ]
    best: dict[str, tuple[int, tuple[str, ...]]] = {boite_id: (0, ())}
    while queue:
        hops, signature, node, object_path, qualified = queue.pop(0)
        if best.get(node) != (hops, signature):
            continue
        if node in sites:
            return _RootRoute(True, tuple(sorted(set(object_path))), tuple(sorted(set(qualified))))
        for neighbor, cable_id, gap_id in sorted(
            adjacency.get(node, ()), key=lambda item: (item[1], item[0])
        ):
            next_signature = (*signature, f"{cable_id}>{neighbor}")
            candidate = (hops + 1, next_signature)
            if neighbor in best and best[neighbor] <= candidate:
                continue
            best[neighbor] = candidate
            queue.append((
                hops + 1,
                next_signature,
                neighbor,
                (*object_path, cable_id, neighbor),
                qualified if gap_id is None else (*qualified, gap_id),
            ))
    return _RootRoute(False)


def _port_constraint(
    candidate_id: str, boite: Mapping[str, Any], profile: Mapping[str, Any]
) -> ConstraintResult:
    capacity = profile.get("capacity")
    fields = capacity.get("available_port_fields") if isinstance(capacity, Mapping) else None
    if not isinstance(fields, Sequence) or isinstance(fields, (str, bytes)):
        fields = ()
    observed: list[tuple[str, Decimal]] = []
    invalid_fields: list[str] = []
    for field in fields:
        name = _text(field)
        raw_value = boite.get(name)
        if not name or _text(raw_value) == "":
            continue
        try:
            value = Decimal(_text(raw_value))
        except (InvalidOperation, ValueError):
            invalid_fields.append(name)
            continue
        if not value.is_finite():
            invalid_fields.append(name)
            continue
        observed.append((name, value))
    if invalid_fields:
        return ConstraintResult(
            rule_id="CAPACITY_PORT_EVIDENCE",
            status=ConstraintStatus.UNVERIFIABLE,
            hard_constraint=True,
            message="Available-port evidence is not a finite numeric value.",
            candidate_ids=[candidate_id],
            details={"invalid_fields": sorted(invalid_fields)},
        )
    if not observed:
        return ConstraintResult(
            rule_id="CAPACITY_PORT_EVIDENCE",
            status=ConstraintStatus.UNVERIFIABLE,
            hard_constraint=True,
            message="No explicit available-port evidence was supplied.",
            candidate_ids=[candidate_id],
            details={"missing_input": "EXPLICIT_AVAILABLE_PORTS"},
        )
    distinct = {value for _field, value in observed}
    if len(distinct) != 1:
        return ConstraintResult(
            rule_id="CAPACITY_PORT_EVIDENCE",
            status=ConstraintStatus.UNVERIFIABLE,
            hard_constraint=True,
            message="Available-port fields contain conflicting values.",
            candidate_ids=[candidate_id],
            details={"fields": [field for field, _value in observed]},
        )
    field, value = observed[0]
    available = int(value) if value == value.to_integral_value() else float(value)
    return ConstraintResult(
        rule_id="CAPACITY_PORT_EVIDENCE",
        status=ConstraintStatus.PASS if value > 0 else ConstraintStatus.FAIL,
        hard_constraint=True,
        message=(
            "Explicit available-port evidence permits one candidate connection."
            if value > 0
            else "Explicit available-port evidence has no remaining port."
        ),
        candidate_ids=[candidate_id],
        details={"field": field, "available_ports": available},
    )


def _premise_mode_evidence(
    premise: Mapping[str, Any], profile: Mapping[str, Any]
) -> tuple[bool, dict[str, Any] | None]:
    drop = profile.get("drop_connection")
    rule = drop.get("required_premise_mode") if isinstance(drop, Mapping) else None
    if not isinstance(rule, Mapping):
        return True, None
    field = _text(rule.get("field"))
    allowed = rule.get("allowed_values")
    if not field or not isinstance(allowed, Sequence) or isinstance(allowed, (str, bytes)):
        raise DropRoutingError(
            "DROP_PROFILE_INVALID",
            "drop_connection.required_premise_mode requires field and allowed_values",
        )
    normalized = sorted({_upper(value) for value in allowed if _text(value)})
    if not normalized:
        raise DropRoutingError(
            "DROP_PROFILE_INVALID", "required premise mode allowed_values must not be empty"
        )
    observed = _upper(premise.get(field))
    return observed in normalized, {
        "field": field,
        "observed": _text(premise.get(field)) or None,
        "allowed_values": normalized,
    }


def _pass_constraint(
    rule_id: str, candidate_id: str, message: str, details: Mapping[str, Any]
) -> ConstraintResult:
    return ConstraintResult(
        rule_id=rule_id,
        status=ConstraintStatus.PASS,
        hard_constraint=True,
        message=message,
        candidate_ids=[candidate_id],
        details=dict(details),
    )


def _gap_endpoints(gap) -> tuple[str, str]:
    boites = [item for item in gap.object_ids if item.startswith("BOITE:")]
    premises = [item for item in gap.object_ids if item.startswith("IMB:")]
    if len(boites) != 1 or len(premises) != 1:
        raise DropRoutingError(
            "UNCONNECTED_GAP_INVALID",
            "unconnected premise gap must bind one BOITE and one IMB",
            gap_id=gap.gap_id,
        )
    return boites[0], premises[0]


def _blocked(gap_id: str, *inputs: str) -> dict[str, Any]:
    return {"gap_id": gap_id, "blocking_inputs": sorted(set(inputs))}


def generate_drop_scenario(
    package: DesignInputPackage,
    inventory: GapInventory,
    selected_gap_ids: Sequence[str],
    profile: Mapping[str, Any],
    *,
    gap_decisions: Mapping[str, Any] | None = None,
) -> Scenario:
    """Create deterministic, unpublished candidates for selected premise gaps."""

    if not isinstance(package, DesignInputPackage):
        raise TypeError("package must be a DesignInputPackage")
    if not isinstance(inventory, GapInventory):
        raise TypeError("inventory must be a GapInventory")
    if package.manifest.conversion_run_id != inventory.input_version:
        raise DropRoutingError(
            "INPUT_VERSION_MISMATCH", "gap inventory does not belong to the input package"
        )
    if not isinstance(profile, Mapping):
        raise TypeError("profile must be a mapping")
    if _text(profile.get("rule_version")) != inventory.rule_version:
        raise DropRoutingError(
            "RULE_VERSION_MISMATCH", "profile does not match the gap inventory"
        )
    selected = inventory.select(selected_gap_ids, kind=GapKind.UNCONNECTED_PREMISE)
    decisions = _normalized_decisions(inventory, gap_decisions)
    scenario_id = _canonical_digest(
        {
            "input_version": inventory.input_version,
            "rule_version": inventory.rule_version,
            "profile": inventory.profile,
            "selected_gap_ids": [gap.gap_id for gap in selected],
            "gap_decisions": {
                gap_id: status.value for gap_id, status in sorted(decisions.items())
            },
            "generation_rule": DROP_GENERATION_RULE,
        },
        "SCN-DROP-",
    )
    graph = EvidenceNetworkGraph.from_input(package, profile)
    boites = _rows(package, "BOITE")
    premises = _rows(package, "IMB")
    candidates: list[CandidateObject] = []
    blocked_gaps: list[dict[str, Any]] = []
    route_by_candidate: dict[str, SupportedRoute] = {}
    gap_by_candidate: dict[str, Any] = {}

    for gap in selected:
        boite_id, premise_id = _gap_endpoints(gap)
        mode_allowed, mode_evidence = _premise_mode_evidence(
            premises[premise_id], profile
        )
        if not mode_allowed:
            blocked_gaps.append(_blocked(gap.gap_id, "PREMISE_CONNECTION_MODE"))
            continue
        root = _root_route(package, inventory, boite_id, decisions)
        if not root.reachable:
            blocked_gaps.append(_blocked(gap.gap_id, "SERVICE_ROOT_REACHABILITY"))
            continue
        route = graph.shortest_supported_route(boite_id, premise_id)
        if route.blocking_inputs or route.geometry is None:
            blocked_gaps.append(_blocked(gap.gap_id, *route.blocking_inputs))
            continue
        candidate_id = _canonical_digest(
            {
                "scenario_id": scenario_id,
                "gap_id": gap.gap_id,
                "source_object_ids": list(route.source_object_ids),
                "support_ids": list(route.support_ids),
                "geometry_wkb": route.geometry.wkb_hex,
            },
            "CAND-DROP-",
        )
        source_objects = sorted({*root.source_object_ids, *route.source_object_ids})
        custom_constraints = [
            _pass_constraint(
                "EXPLICIT_SERVICE_RELATION",
                candidate_id,
                "Gap evidence binds the premise to one service BOITE.",
                {"gap_id": gap.gap_id, "boite_id": boite_id, "premise_id": premise_id},
            ),
            _pass_constraint(
                "SERVICE_ROOT_REACHABLE",
                candidate_id,
                "Service BOITE is connected to a SITE by explicit CABLE endpoints.",
                {"source_object_ids": list(root.source_object_ids)},
            ),
            _pass_constraint(
                "SUPPORTED_CARRIER_PATH",
                candidate_id,
                "Candidate route reuses profile-authorized, explicitly related carrier support.",
                {
                    "working_crs": route.working_crs,
                    "support_ids": list(route.support_ids),
                    "segment_sources": [dict(item) for item in route.segment_sources],
                },
            ),
            _port_constraint(candidate_id, boites[boite_id], profile),
        ]
        if mode_evidence is not None:
            custom_constraints.append(_pass_constraint(
                "PREMISE_CONNECTION_MODE",
                candidate_id,
                "Drawing-scoped premise connection mode permits this carrier class.",
                mode_evidence,
            ))
        candidate = CandidateObject(
            scenario_id=scenario_id,
            candidate_id=candidate_id,
            candidate_kind=CandidateKind.DESIGN_CANDIDATE,
            feature_type="CABLE",
            source_objects=source_objects,
            generation_rule=DROP_GENERATION_RULE,
            design_reason=(
                "Selected premise has an explicit service BOITE but no explicit customer-drop cable; "
                "the proposal follows recorded carrier evidence and requires human review."
            ),
            input_version=inventory.input_version,
            rule_version=inventory.rule_version,
            confidence=0.0,
            review_required=True,
            constraint_results=custom_constraints,
            proposed_geometry=route.geometry,
            code=None,
            attributes={
                "design_role": "CUSTOMER_DROP",
                "service_boite": boite_id,
                "premise": premise_id,
            },
            extensions={
                "source_gap_id": gap.gap_id,
                "route_length_m": route.length_m,
                "working_crs": route.working_crs,
                "support_ids": list(route.support_ids),
                "segment_sources": [dict(item) for item in route.segment_sources],
                "qualified_gap_decisions": list(root.qualified_gap_ids),
                "confidence_status": "NOT_CALIBRATED",
                "publication_status": "NOT_PUBLISHED",
                "formal_code_status": "UNASSIGNED",
            },
        )
        candidates.append(candidate)
        route_by_candidate[candidate_id] = route
        gap_by_candidate[candidate_id] = gap

    scenario = Scenario(
        scenario_id=scenario_id,
        mode=DesignMode.COMPLETION,
        spatial_status=inventory.spatial_status,
        input_version=inventory.input_version,
        rule_version=inventory.rule_version,
        input_manifest_ref=Path(package.manifest.path).as_posix(),
        profile=inventory.profile,
        candidate_objects=candidates,
        candidate_relations=[],
        metadata={
            "generation_rule": DROP_GENERATION_RULE,
            "selected_gap_ids": [gap.gap_id for gap in selected],
            "blocked_gaps": blocked_gaps,
            "candidate_count": len(candidates),
            "standards": list(profile.get("standards") or []),
        },
    )
    known_object_ids = {
        _fact_id(layer, feature.to_dict())
        for layer, frame in package.layers.items()
        for _, feature in frame.iterrows()
    }
    structural = evaluate_structural_constraints(
        scenario, known_object_ids=known_object_ids, metric_outputs_requested=True
    )
    for candidate in candidates:
        candidate.constraint_results.extend(
            item for item in structural if candidate.candidate_id in item.candidate_ids
        )
    scenario.metadata["scenario_constraints"] = [
        item.to_record() for item in structural if not item.candidate_ids
    ]
    scenario.metadata["candidate_sources"] = {
        candidate_id: {
            "gap": gap_by_candidate[candidate_id].to_record(),
            "route": {
                "source_object_ids": list(route_by_candidate[candidate_id].source_object_ids),
                "support_ids": list(route_by_candidate[candidate_id].support_ids),
            },
        }
        for candidate_id in sorted(route_by_candidate)
    }
    return scenario


__all__ = ["DROP_GENERATION_RULE", "DropRoutingError", "generate_drop_scenario"]
