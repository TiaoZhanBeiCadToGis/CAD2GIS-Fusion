from __future__ import annotations

import json
from types import SimpleNamespace

import pandas as pd
import pytest
from shapely.geometry import Point

from cad2gis.ai_design.evidence import build_evidence_packet
from cad2gis.ai_design.guardrails import AiGuardrailError, validate_design_intent
from cad2gis.ai_design.models import AiPlanningRun
from cad2gis.design.gaps import EngineeringGap, GapKind, GapSeverity


def test_evidence_packet_contains_only_selected_reachable_evidence(
    ai_workspace, standard_chunks
) -> None:
    gap_id = ai_workspace._inventory.gaps[0].gap_id
    packet = build_evidence_packet(ai_workspace, [gap_id], standard_chunks)
    encoded = json.dumps(packet.to_record(), ensure_ascii=False)

    assert "IMB:1" in packet.fact_refs
    assert "BOITE:B1" in packet.fact_refs
    assert "IMB:UNRELATED" not in encoded
    assert "OPENAI_API_KEY" not in encoded
    assert "must-not-leak" not in encoded
    assert packet.input_sha256 == "A" * 64


def test_selected_anchor_does_not_fan_out_to_unselected_premises(
    ai_workspace, standard_chunks
) -> None:
    original = ai_workspace._inventory.gaps[0]
    selected = EngineeringGap.create(
        input_version=ai_workspace._inventory.input_version,
        kind=GapKind.UNCONNECTED_PREMISE,
        severity=GapSeverity.REVIEW,
        layer="IMB",
        object_ids=("IMB:1", "BOITE:B1"),
        rule_id=original.rule_id,
        summary=original.summary,
        evidence=original.evidence,
        allowed_actions=original.allowed_actions,
    )
    ai_workspace._inventory.gaps = (selected,)
    unrelated = pd.DataFrame([
        {"CODE": f"U-{index}", "TYPE_IMB": "HOUSE", "geometry": Point(index, 9)}
        for index in range(12)
    ])
    ai_workspace._package.layers["IMB"] = pd.concat(
        [ai_workspace._package.layers["IMB"], unrelated], ignore_index=True
    )
    extra_relations = tuple(
        SimpleNamespace(
            rule_id="REL-001",
            relation_type="SERVICE",
            confirmation_status="CONFIRMED",
            source_layer="IMB",
            source_code=f"U-{index}",
            target_layer="BOITE",
            target_object_code="B1",
        )
        for index in range(12)
    )
    ai_workspace._package.relations = (
        *ai_workspace._package.relations,
        *extra_relations,
    )

    packet = build_evidence_packet(ai_workspace, [selected.gap_id], standard_chunks)

    assert set(packet.fact_refs) == {"IMB:1", "BOITE:B1"}
    assert len(packet.network_paths) == 1


def test_guardrail_rejects_fabricated_reference_and_unproven_number(
    packet, valid_intent
) -> None:
    record = valid_intent(packet)
    record["anchor_refs"] = ["BOITE:MADE-UP"]
    record["proposed_actions"][0]["capacity"] = 128

    with pytest.raises(AiGuardrailError, match="AI_REFERENCE_INVALID"):
        validate_design_intent(record, packet)


def test_guardrail_accepts_source_backed_numeric_value(packet, valid_intent) -> None:
    intent = validate_design_intent(valid_intent(packet), packet)

    assert intent.intent_id.startswith("INT-")
    assert intent.proposed_actions[0]["capacity"] == 8


def test_guardrail_rejects_unproven_number(packet, valid_intent) -> None:
    record = valid_intent(packet)
    record["proposed_actions"][0]["capacity"] = 128

    with pytest.raises(AiGuardrailError, match="AI_NUMBER_UNPROVEN"):
        validate_design_intent(record, packet)


def test_guardrail_rejects_coordinates_and_formal_codes(packet, valid_intent) -> None:
    record = valid_intent(packet)
    record["proposed_actions"][0]["coordinates"] = [[0, 0], [5, 0]]

    with pytest.raises(AiGuardrailError, match="AI_GEOMETRY_FORBIDDEN"):
        validate_design_intent(record, packet)

    record = valid_intent(packet)
    record["proposed_actions"][0]["formal_code"] = "CABLE-INVENTED-1"
    with pytest.raises(AiGuardrailError, match="AI_FORMAL_CODE_FORBIDDEN"):
        validate_design_intent(record, packet)


def test_guardrail_rejects_unknown_schema_keys(packet, valid_intent) -> None:
    record = valid_intent(packet)
    record["temperature"] = 0.7

    with pytest.raises(AiGuardrailError, match="AI_SCHEMA_INVALID"):
        validate_design_intent(record, packet)


def test_selected_premise_cannot_become_cable_repair(ai_workspace, standard_chunks, valid_intent):
    gap_id = ai_workspace._inventory.gaps[0].gap_id
    packet = build_evidence_packet(ai_workspace, [gap_id], standard_chunks)
    record = valid_intent(packet)
    record["task_kind"] = "CABLE_REPAIR"
    with pytest.raises(AiGuardrailError, match="AI_TASK_SCOPE_MISMATCH"):
        validate_design_intent(record, packet)


def test_packet_is_immutable_and_planning_run_allows_at_most_three(packet, valid_intent) -> None:
    with pytest.raises(TypeError):
        packet.fact_objects[0]["layer"] = "CABLE"

    intent = validate_design_intent(valid_intent(packet), packet)
    values = {
        "status": "PLANNED",
        "actual_model_inference": True,
        "model": "qwen3:4b",
        "model_digest": "fixture-model-digest",
        "knowledge_index_digest": "fixture-index-digest",
        "intents": (intent, intent, intent, intent),
        "packet_id": packet.packet_id,
        "prompt_version": "fixture-v1",
    }
    with pytest.raises(ValueError, match="at most three"):
        AiPlanningRun.create(**values)
