from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from cad2gis.design.gaps import (
    EngineeringGap,
    GapDecision,
    GapDecisionStatus,
    GapInventory,
    GapKind,
    GapSeverity,
    load_gap_inventory,
    stable_gap_id,
    write_gap_inventory,
)


def _gap(
    *,
    input_version: str = "input-v1",
    kind: GapKind | str = GapKind.UNCONNECTED_PREMISE,
    object_ids=("IMB:I-1", "BOITE:B-1"),
) -> EngineeringGap:
    return EngineeringGap.create(
        input_version=input_version,
        kind=kind,
        severity=GapSeverity.WARNING,
        layer="IMB",
        object_ids=object_ids,
        rule_id="UNCONNECTED_PREMISE_V1",
        summary="No explicit customer drop relation was found.",
        evidence=[{"field": "BPE_CODE", "value": "B-1"}],
        allowed_actions=["GENERATE_DROP", "NEEDS_INFORMATION"],
        blocking_inputs=[],
        metrics={"service_relation": "CONFIRMED"},
    )


def _inventory(*gaps: EngineeringGap) -> GapInventory:
    return GapInventory.create(
        input_version="input-v1",
        rule_version="rules-v1",
        profile="synthetic",
        spatial_status="GEOREFERENCED",
        gaps=list(gaps) or [_gap()],
        source_gpkg_sha256="A" * 64,
    )


def test_gap_id_is_independent_of_object_order_but_version_pinned():
    forward = stable_gap_id(
        "input-v1", "UNCONNECTED_PREMISE", "RULE-V1", ["IMB:I-1", "BOITE:B-1"]
    )
    reverse = stable_gap_id(
        "input-v1", GapKind.UNCONNECTED_PREMISE, "RULE-V1", ["BOITE:B-1", "IMB:I-1"]
    )

    assert forward == reverse
    assert forward.startswith("GAP-") and len(forward) == 24
    assert stable_gap_id(
        "input-v2", "UNCONNECTED_PREMISE", "RULE-V1", ["BOITE:B-1", "IMB:I-1"]
    ) != forward


def test_inventory_sorts_gaps_counts_kinds_and_detaches_nested_values():
    evidence = [{"field": "TOPOLOGY_STATUS", "value": "PARTIAL"}]
    cable = EngineeringGap.create(
        input_version="input-v1",
        kind="SUSPECT_CABLE",
        severity="REVIEW",
        layer="CABLE",
        object_ids=["CABLE:C-2"],
        rule_id="CABLE_TOPOLOGY_STATUS_V1",
        summary="Cable topology needs review.",
        evidence=evidence,
        allowed_actions=["CONFIRMED_VALID", "EXCLUDED", "NEEDS_INFORMATION"],
    )
    inventory = _inventory(_gap(object_ids=("IMB:I-2", "BOITE:B-1")), cable)
    evidence[0]["value"] = "caller-mutated"

    assert [item.kind for item in inventory.gaps] == [
        GapKind.SUSPECT_CABLE,
        GapKind.UNCONNECTED_PREMISE,
    ]
    assert inventory.counts == {"SUSPECT_CABLE": 1, "UNCONNECTED_PREMISE": 1}
    assert inventory.gaps[0].evidence[0]["value"] == "PARTIAL"
    assert len(inventory.business_digest) == 64


def test_inventory_roundtrip_is_stable_and_detects_tampering(tmp_path):
    inventory = _inventory()
    target = tmp_path / "design" / "gap_inventory.json"

    write_gap_inventory(inventory, target)
    first_bytes = target.read_bytes()
    loaded = load_gap_inventory(target)
    write_gap_inventory(loaded, target)

    assert loaded.to_record() == inventory.to_record()
    assert target.read_bytes() == first_bytes
    payload = json.loads(target.read_text(encoding="utf-8"))
    payload["gaps"][0]["summary"] = "tampered"
    target.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="digest"):
        load_gap_inventory(target)


def test_inventory_select_rejects_unknown_or_wrong_kind():
    inventory = _inventory()
    gap_id = inventory.gaps[0].gap_id

    assert inventory.select([gap_id], kind="UNCONNECTED_PREMISE") == inventory.gaps
    with pytest.raises(ValueError, match="Unknown gap_id"):
        inventory.select(["GAP-UNKNOWN"])
    with pytest.raises(ValueError, match="kind"):
        inventory.select([gap_id], kind="SUSPECT_CABLE")


def test_inventory_rejects_gap_from_another_input_version():
    with pytest.raises(ValueError, match="pinned"):
        _inventory(_gap(input_version="input-v2"))


@pytest.mark.parametrize(
    "field,value,error",
    [
        ("object_ids", [], "object_ids"),
        ("allowed_actions", [], "allowed_actions"),
        ("metrics", {"distance": float("nan")}, "JSON"),
        ("layer", "UNKNOWN", "layer"),
    ],
)
def test_gap_rejects_invalid_contract_values(field, value, error):
    kwargs = dict(
        input_version="input-v1",
        kind="UNCONNECTED_PREMISE",
        severity="WARNING",
        layer="IMB",
        object_ids=["IMB:I-1"],
        rule_id="RULE-V1",
        summary="Synthetic contract test.",
        evidence=[{"source": "synthetic"}],
        allowed_actions=["NEEDS_INFORMATION"],
        metrics={},
    )
    kwargs[field] = value
    with pytest.raises((TypeError, ValueError), match=error):
        EngineeringGap.create(**kwargs)


def test_needs_information_decision_requires_missing_items_and_is_version_pinned():
    inventory = _inventory()
    gap = inventory.gaps[0]
    at = datetime(2026, 9, 8, tzinfo=timezone.utc)
    decision = GapDecision.create(
        inventory,
        gap,
        GapDecisionStatus.NEEDS_INFORMATION,
        actor="GIS-A",
        reason="Port ledger is absent.",
        missing_information=["BOITE port ledger"],
        sequence=1,
        decided_at=at,
    )

    assert decision.input_version == inventory.input_version
    assert decision.rule_version == inventory.rule_version
    assert decision.decided_at == at
    assert decision.decision_id.startswith("GDEC-")
    assert GapDecision.from_record(decision.to_record()) == decision

    with pytest.raises(ValueError, match="missing_information"):
        GapDecision.create(
            inventory,
            gap,
            "NEEDS_INFORMATION",
            actor="GIS-A",
            reason="Evidence absent.",
            sequence=2,
        )


def test_non_missing_information_decision_rejects_invented_missing_items():
    inventory = _inventory()
    gap = inventory.gaps[0]
    with pytest.raises(ValueError, match="missing_information"):
        GapDecision.create(
            inventory,
            gap,
            "CONFIRMED_VALID",
            actor="GIS-A",
            reason="Checked against source.",
            missing_information=["not applicable"],
            sequence=1,
        )


def test_decision_record_rejects_identity_tampering():
    inventory = _inventory()
    decision = GapDecision.create(
        inventory,
        inventory.gaps[0],
        "CONFIRMED_VALID",
        actor="GIS-A",
        reason="Checked against source.",
        sequence=1,
        decided_at=datetime(2026, 9, 8, tzinfo=timezone.utc),
    )
    record = decision.to_record()
    record["reason"] = "tampered"

    with pytest.raises(ValueError, match="decision_id"):
        GapDecision.from_record(record)
