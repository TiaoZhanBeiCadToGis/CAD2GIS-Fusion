"""Generate review-only customer-drop candidates from selected gap records."""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from .constraints import evaluate_structural_constraints
from .gap_analysis import design_profile_digest
from .gaps import (
    GapDecision,
    GapDecisionStatus,
    GapInventory,
    GapKind,
    gap_decision_context,
    normalize_gap_decisions,
)
from .input_package import DesignInputPackage
from .models import (
    CandidateKind,
    CandidateObject,
    ConstraintResult,
    ConstraintStatus,
    DesignMode,
    Scenario,
)
from .network_graph import EvidenceNetworkGraph, SupportedRoute, normalize_routing_options
from .provenance import portable_manifest_reference


DROP_GENERATION_RULE = "CUSTOMER_DROP_SUPPORTED_ROUTE_V2"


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
    qualified_decisions: tuple[GapDecision, ...] = ()
    review_required_cable_ids: tuple[str, ...] = ()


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
    handle = _text(row.get("HANDLE"))
    return tuple(sorted({
        value for value in (
            _text(row.get("CODE")), handle, f"HANDLE:{handle}" if handle else ""
        ) if value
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


def _root_route(
    package: DesignInputPackage,
    inventory: GapInventory,
    boite_id: str,
    decisions: Mapping[str, GapDecision],
) -> _RootRoute:
    sites = _rows(package, "SITE")
    boites = _rows(package, "BOITE")
    cables = _rows(package, "CABLE")
    endpoint_index = _alias_index({**sites, **boites})
    suspect_by_cable: dict[str, str] = {}
    geometry_bad: set[str] = set()
    for gap in inventory.gaps:
        if gap.kind is not GapKind.SUSPECT_CABLE:
            continue
        issue = str((gap.metrics or {}).get("geometry_issue") or "")
        for object_id in gap.object_ids:
            if object_id.startswith("CABLE:"):
                suspect_by_cable[object_id] = gap.gap_id
                if issue:
                    geometry_bad.add(object_id)

    adjacency: defaultdict[str, list[tuple[str, str, str | None]]] = defaultdict(list)
    evidence_bad: set[str] = set()
    for cable_id in sorted(cables):
        # A topology/role review flag describes conversion confidence, not the
        # existence of an endpoint pair. Only invalid geometry or an explicit
        # EXCLUDED decision removes the physical link; both are still reported.
        if cable_id in geometry_bad:
            evidence_bad.add(cable_id)
            continue
        gap_id = suspect_by_cable.get(cable_id)
        if gap_id:
            decision = decisions.get(gap_id)
            if decision is not None and decision.status is GapDecisionStatus.EXCLUDED:
                evidence_bad.add(cable_id)
                continue
        cable = cables[cable_id]
        origin = endpoint_index.get(_text(cable.get("ORIGINE")), ())
        target = endpoint_index.get(_text(cable.get("EXTREMITE")), ())
        if len(origin) != 1 or len(target) != 1 or origin[0] == target[0]:
            evidence_bad.add(cable_id)
            continue
        adjacency[origin[0]].append((target[0], cable_id, gap_id))
        adjacency[target[0]].append((origin[0], cable_id, gap_id))

    if boite_id not in boites:
        return _RootRoute(False)
    queue: list[
        tuple[int, tuple[str, ...], str, tuple[str, ...],
              tuple[GapDecision, ...], tuple[str, ...]]
    ] = [
        (0, (), boite_id, (boite_id,), (), ())
    ]
    best: dict[str, tuple[int, tuple[str, ...]]] = {boite_id: (0, ())}
    while queue:
        hops, signature, node, object_path, qualified, review = queue.pop(0)
        if best.get(node) != (hops, signature):
            continue
        if node in sites:
            return _RootRoute(
                True,
                tuple(sorted(set(object_path))),
                tuple(sorted(set(qualified), key=lambda item: item.gap_id)),
                tuple(sorted(set(review))),
            )
        for neighbor, cable_id, gap_id in sorted(
            adjacency.get(node, ()), key=lambda item: (item[1], item[0])
        ):
            next_signature = (*signature, f"{cable_id}>{neighbor}")
            candidate = (hops + 1, next_signature)
            if neighbor in best and best[neighbor] <= candidate:
                continue
            best[neighbor] = candidate
            decision = None if gap_id is None else decisions.get(gap_id)
            next_review = review
            next_qualified = qualified
            if gap_id is not None:
                # No positive qualification yet: the source endpoint pair still
                # proves the link, but the route stays visibly review-required.
                if decision is None or decision.status is not GapDecisionStatus.CONFIRMED_VALID:
                    next_review = (*review, cable_id)
                if decision is not None and decision.status is GapDecisionStatus.CONFIRMED_VALID:
                    next_qualified = (*qualified, decision)
            queue.append((
                hops + 1,
                next_signature,
                neighbor,
                (*object_path, cable_id, neighbor),
                next_qualified,
                next_review,
            ))
    return _RootRoute(False, (), (), tuple(sorted(evidence_bad)))


def _port_constraint(
    candidate_id: str,
    boite_id: str,
    boite: Mapping[str, Any],
    profile: Mapping[str, Any],
    scenario_candidate_demand: int,
) -> tuple[ConstraintResult, dict[str, Any] | None]:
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
        ), None
    if not observed:
        return ConstraintResult(
            rule_id="CAPACITY_PORT_EVIDENCE",
            status=ConstraintStatus.UNVERIFIABLE,
            hard_constraint=True,
            message="No explicit available-port evidence was supplied.",
            candidate_ids=[candidate_id],
            details={"missing_input": "EXPLICIT_AVAILABLE_PORTS"},
        ), None
    distinct = {value for _field, value in observed}
    if len(distinct) != 1:
        return ConstraintResult(
            rule_id="CAPACITY_PORT_EVIDENCE",
            status=ConstraintStatus.UNVERIFIABLE,
            hard_constraint=True,
            message="Available-port fields contain conflicting values.",
            candidate_ids=[candidate_id],
            details={"fields": [field for field, _value in observed]},
        ), None
    field, value = observed[0]
    if value != value.to_integral_value() or value < 0:
        return ConstraintResult(
            rule_id="CAPACITY_PORT_EVIDENCE",
            status=ConstraintStatus.UNVERIFIABLE,
            hard_constraint=True,
            message="Available-port evidence must be a non-negative integer.",
            candidate_ids=[candidate_id],
            details={"invalid_fields": [field]},
        ), None
    available = int(value)
    constraint = ConstraintResult(
        rule_id="CAPACITY_PORT_EVIDENCE",
        status=ConstraintStatus.PASS if value > 0 else ConstraintStatus.FAIL,
        hard_constraint=True,
        message=(
            "Explicit available-port evidence permits a reviewed subset of candidates."
            if value > 0
            else "Explicit available-port evidence has no remaining port."
        ),
        candidate_ids=[candidate_id],
        details={
            "field": field,
            "available_ports": available,
            "scenario_candidate_demand": scenario_candidate_demand,
            "selection_required": scenario_candidate_demand > available,
        },
    )
    budget = {
        "resource_type": "BOITE_AVAILABLE_PORTS",
        "resource_id": boite_id,
        "available_units": available,
        "units_per_candidate": 1,
        "evidence_field": field,
        "scenario_candidate_demand": scenario_candidate_demand,
    }
    return constraint, budget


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


def _service_relation_matches(
    premise_id: str,
    boite_id: str,
    premises: Mapping[str, Mapping[str, Any]],
    boites: Mapping[str, Mapping[str, Any]],
    profile: Mapping[str, Any],
) -> bool:
    premise = premises.get(premise_id)
    if premise is None or boite_id not in boites:
        return False
    config = profile["drop_connection"]
    references = {
        _text(premise.get(field))
        for field in config["service_reference_fields"]
        if _text(premise.get(field))
    }
    if not references:
        return False
    boite_aliases = _alias_index(boites)
    resolved: set[str] = set()
    for reference in references:
        matches = boite_aliases.get(reference, ())
        if len(matches) != 1:
            return False
        resolved.add(matches[0])
    if resolved != {boite_id}:
        return False
    accepted = {_upper(value) for value in config["accepted_service_statuses"]}
    statuses = [
        _upper(premise.get(field))
        for field in config["service_status_fields"]
        if _text(premise.get(field))
    ]
    return bool(statuses) and all(status in accepted for status in statuses)


def _blocked(gap_id: str, *inputs: str) -> dict[str, Any]:
    return {"gap_id": gap_id, "blocking_inputs": sorted(set(inputs))}


def generate_drop_scenario(
    package: DesignInputPackage,
    inventory: GapInventory,
    selected_gap_ids: Sequence[str],
    profile: Mapping[str, Any],
    *,
    gap_decisions: Mapping[str, GapDecision | Mapping[str, Any]] | None = None,
    ai_context: Mapping[str, Any] | None = None,
    routing_options: Mapping[str, Any] | None = None,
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
    try:
        profile_digest = design_profile_digest(profile)
    except (TypeError, ValueError) as exc:
        raise DropRoutingError("DROP_PROFILE_INVALID", str(exc)) from exc
    if not inventory.profile_digest or profile_digest != inventory.profile_digest:
        raise DropRoutingError(
            "PROFILE_DIGEST_MISMATCH",
            "normalized profile content does not match the gap inventory",
        )
    routing = normalize_routing_options(routing_options)
    selected = inventory.select(selected_gap_ids, kind=GapKind.UNCONNECTED_PREMISE)
    try:
        decisions = normalize_gap_decisions(inventory, gap_decisions)
        decision_records, decision_digest, decision_revision = gap_decision_context(
            decisions
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise DropRoutingError("GAP_DECISIONS_INVALID", str(exc)) from exc
    scenario_identity = {
            "input_version": inventory.input_version,
            "rule_version": inventory.rule_version,
            "profile": inventory.profile,
            "profile_digest": profile_digest,
            "inventory_business_digest": inventory.business_digest,
            "selected_gap_ids": [gap.gap_id for gap in selected],
            "gap_decision_digest": decision_digest,
            "generation_rule": DROP_GENERATION_RULE,
            "routing_options": routing,
        }
    if ai_context is not None:
        scenario_identity["ai_context"] = dict(ai_context)
    scenario_id = _canonical_digest(scenario_identity, "SCN-DROP-")
    graph = EvidenceNetworkGraph.from_input(package, profile)
    boites = _rows(package, "BOITE")
    premises = _rows(package, "IMB")
    candidates: list[CandidateObject] = []
    blocked_gaps: list[dict[str, Any]] = []
    route_by_candidate: dict[str, SupportedRoute] = {}
    gap_by_candidate: dict[str, Any] = {}
    route_evaluations: dict[str, Any] = {}

    for gap in selected:
        boite_id, premise_id = _gap_endpoints(gap)
        selected_decision = decisions.get(gap.gap_id)
        if (
            selected_decision is not None
            and selected_decision.status is GapDecisionStatus.NEEDS_INFORMATION
        ):
            blocked_gaps.append(
                _blocked(gap.gap_id, "GAP_DECISION_NEEDS_INFORMATION")
            )
            continue
        if not _service_relation_matches(
            premise_id, boite_id, premises, boites, profile
        ):
            blocked_gaps.append(_blocked(gap.gap_id, "EXPLICIT_SERVICE_RELATION"))
            continue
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
        route = graph.shortest_supported_route(boite_id, premise_id, routing_options=routing)
        route_evaluations[gap.gap_id] = {
            "premise": premise_id, "service_boite": boite_id,
            "route_policy": route.route_policy, "cost": dict(route.cost_components),
            "diagnostics": [dict(item) for item in route.diagnostics],
            "boite_attachment": dict(route.boite_attachment) if route.boite_attachment else None,
            "root_route_review_cables": list(root.review_required_cable_ids),
            "blocking_inputs": list(route.blocking_inputs),
        }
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
        ai_refs = () if ai_context is None else tuple(ai_context.get("source_refs") or ())
        source_objects = sorted({*root.source_object_ids, *route.source_object_ids, *ai_refs})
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
                "ROUTE_POLICY": route.route_policy,
                **({} if ai_context is None else {
                    "AI_INTENT_ID": ai_context["intent_id"],
                    "AI_RUN_ID": ai_context["run_id"],
                    "ROUTE_POLICY": ai_context["route_policy"],
                    "STANDARD_REFS": list(ai_context["standard_refs"]),
                    "EVIDENCE_REFS": list(ai_context["evidence_refs"]),
                    "ACTUAL_MODEL_INFERENCE": bool(ai_context["actual_model_inference"]),
                    "MODEL_DIGEST": ai_context["model_digest"],
                    "KNOWLEDGE_INDEX_DIGEST": ai_context["knowledge_index_digest"],
                }),
            },
            extensions={
                "source_gap_id": gap.gap_id,
                "route_length_m": route.length_m,
                "route_cost": dict(route.cost_components),
                "routing_options": routing,
                "route_diagnostics": [dict(item) for item in route.diagnostics],
                "boite_attachment": dict(route.boite_attachment) if route.boite_attachment else None,
                "root_route_review_cables": list(root.review_required_cable_ids),
                "engineering_acceptance": "NOT_VERIFIED",
                "working_crs": route.working_crs,
                "support_ids": list(route.support_ids),
                "segment_sources": [dict(item) for item in route.segment_sources],
                "qualified_gap_decisions": [
                    item.to_record() for item in root.qualified_decisions
                ],
                "confidence_status": "NOT_CALIBRATED",
                "publication_status": "NOT_PUBLISHED",
                "formal_code_status": "UNASSIGNED",
            },
        )
        candidates.append(candidate)
        route_by_candidate[candidate_id] = route
        gap_by_candidate[candidate_id] = gap

    demand_by_boite: defaultdict[str, int] = defaultdict(int)
    for candidate in candidates:
        demand_by_boite[str(candidate.attributes["service_boite"])] += 1
    for candidate in candidates:
        boite_id = str(candidate.attributes["service_boite"])
        port_constraint, resource_budget = _port_constraint(
            candidate.candidate_id,
            boite_id,
            boites[boite_id],
            profile,
            demand_by_boite[boite_id],
        )
        candidate.constraint_results.append(port_constraint)
        if resource_budget is not None:
            candidate.extensions["resource_budget"] = resource_budget

    scenario = Scenario(
        scenario_id=scenario_id,
        mode=DesignMode.COMPLETION,
        spatial_status=inventory.spatial_status,
        input_version=inventory.input_version,
        rule_version=inventory.rule_version,
        input_manifest_ref=portable_manifest_reference(package.manifest.path),
        profile=inventory.profile,
        candidate_objects=candidates,
        candidate_relations=[],
        metadata={
            "generation_rule": DROP_GENERATION_RULE,
            "selected_gap_ids": [gap.gap_id for gap in selected],
            "blocked_gaps": blocked_gaps,
            "candidate_count": len(candidates),
            "routing_options": routing,
            "route_evaluations": route_evaluations,
            "standards": list(profile.get("standards") or []),
            "source_gpkg_sha256": inventory.source_gpkg_sha256,
            "inventory_business_digest": inventory.business_digest,
            "profile_digest": profile_digest,
            "gap_decision_snapshot": decision_records,
            "gap_decision_digest": decision_digest,
            "gap_decision_revision": decision_revision,
            **({} if ai_context is None else {"ai_context": dict(ai_context)}),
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
