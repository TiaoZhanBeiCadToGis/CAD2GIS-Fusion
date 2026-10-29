"""Execute model-selected intents through deterministic design generators."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from cad2gis.design.drop_routing import generate_drop_scenario
from cad2gis.design.models import ConstraintStatus, Scenario
from cad2gis.design.optimization import generate_optimization_scenario

from .models import DesignIntent, EvidencePacket, TaskKind


@dataclass(frozen=True, slots=True)
class ScenarioExecution:
    intent_id: str
    scenario: Scenario
    constraint_feedback: Mapping[str, Any]
    approvable: bool


def _hard_failures(scenario: Scenario) -> list[dict[str, Any]]:
    failures: list[dict[str, Any]] = []
    failing = {ConstraintStatus.FAIL, ConstraintStatus.UNVERIFIABLE, ConstraintStatus.ERROR}
    for candidate in scenario.candidate_objects:
        for result in candidate.constraint_results:
            if result.hard_constraint and result.status in failing:
                failures.append({
                    "code": result.rule_id,
                    "refs": sorted(set(candidate.source_objects)),
                    "status": result.status.value,
                })
    for item in scenario.metadata.get("blocked_gaps", ()):
        for code in item.get("blocking_inputs", ()):
            failures.append({
                "code": str(code),
                "refs": [str(item.get("gap_id"))],
                "status": "BLOCKED",
            })
    return sorted(failures, key=lambda item: (item["code"], item["refs"]))


def execute_intent(
    intent: DesignIntent,
    packet: EvidencePacket,
    workspace,
    *,
    run_id: str = "AI-RUN-NOT-PERSISTED",
    actual_model_inference: bool = True,
    model_digest: str = "MODEL_DIGEST_NOT_PERSISTED",
    knowledge_index_digest: str = "KNOWLEDGE_INDEX_NOT_PERSISTED",
) -> ScenarioExecution:
    known = set(packet.fact_refs)
    source_refs = tuple(dict.fromkeys((*intent.target_refs, *intent.anchor_refs, *intent.via_refs)))
    unknown = sorted(set(source_refs) - known)
    if unknown:
        raise ValueError(f"AI_REFERENCE_INVALID: {unknown}")

    package, _conversion, profile = workspace._load_or_freeze_input()
    inventory = workspace._validated_inventory(package, profile)
    selected = inventory.select(packet.selected_gap_ids)
    selected_object_refs = {ref for gap in selected for ref in gap.object_ids}
    if not set(intent.target_refs) <= selected_object_refs:
        raise ValueError("AI_TARGET_OUTSIDE_SELECTED_GAPS")
    latest = workspace._latest_gap_decisions(inventory)
    context = {
        "intent_id": intent.intent_id,
        "run_id": run_id,
        "route_policy": intent.route_policy.value,
        "standard_refs": list(intent.standard_refs),
        "evidence_refs": list(intent.evidence_refs),
        "source_refs": list(source_refs),
        "actual_model_inference": actual_model_inference,
        "model_digest": model_digest,
        "knowledge_index_digest": knowledge_index_digest,
    }
    if intent.task_kind is TaskKind.PREMISE_CONNECTION:
        allowed_anchors = {ref for ref in selected_object_refs if ref.startswith("BOITE:")}
        if not set(intent.anchor_refs) <= allowed_anchors:
            raise ValueError("AI_SERVICE_ANCHOR_NOT_BOUND_TO_GAP")
        scenario = generate_drop_scenario(
            package, inventory, packet.selected_gap_ids, profile,
            gap_decisions=latest, ai_context=context,
            routing_options={"route_policy": intent.route_policy.value},
        )
    else:
        scenario = generate_optimization_scenario(
            package, inventory, packet.selected_gap_ids, profile,
            gap_decisions=latest, ai_context=context,
        )

    failures = _hard_failures(scenario)
    if intent.task_kind is TaskKind.ROUTE_OPTIMIZATION and not intent.via_refs:
        failures.append({
            "code": "AI_ROUTE_EVIDENCE_MISSING",
            "refs": list(intent.target_refs),
            "status": "UNVERIFIABLE",
        })
    feedback = {
        "intent_id": intent.intent_id,
        "scenario_id": scenario.scenario_id,
        "hard_failures": failures,
        "unverifiable": [item for item in failures if item["status"] == "UNVERIFIABLE"],
    }
    return ScenarioExecution(
        intent_id=intent.intent_id,
        scenario=scenario,
        constraint_feedback=feedback,
        approvable=bool(scenario.candidate_objects) and not failures,
    )


__all__ = ["ScenarioExecution", "execute_intent"]
