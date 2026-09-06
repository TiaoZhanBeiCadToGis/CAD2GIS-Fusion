from __future__ import annotations

import pytest

from cad2gis.capability_model import (
    CapabilityFinding,
    CapabilityName,
    CapabilityPhase,
    CapabilityReport,
    CapabilityStatus,
)
from cad2gis.capability_plan import build_strategy_plan


def _finding(name, status=CapabilityStatus.AVAILABLE, **settings):
    return CapabilityFinding(
        name=name,
        phase=CapabilityPhase.DELIVERY,
        status=status,
        reason_codes=(f"{status.value}_TEST",),
        evidence_refs=(f"TEST:{name.value}",),
        settings=settings,
    )


def _report(*findings):
    by_name = {item.name: item for item in findings}
    for name in CapabilityName:
        by_name.setdefault(name, _finding(name, CapabilityStatus.ABSENT))
    return CapabilityReport(tuple(by_name.values()))


def test_zone_hierarchy_runs_after_network_and_service_relationships():
    report = _report(
        _finding(CapabilityName.SUPPORT_COLOCATION),
        _finding(CapabilityName.ROOTED_OPTICAL_NETWORK),
        _finding(CapabilityName.HOMEPASS_AREA_SERVICE),
        _finding(CapabilityName.SERVICE_ZONE_HIERARCHY),
    )

    plan = build_strategy_plan(report)
    order = [step.step_id for step in plan.enabled_steps]

    assert order.index("rooted_optical_network") < order.index("service_zone_hierarchy")
    assert order.index("homepass_area_service") < order.index("service_zone_hierarchy")
    assert plan.service_strategy == "homepass_fat_area"


def test_conflicting_support_colocation_blocks_dependents_only():
    report = _report(
        _finding(CapabilityName.SUPPORT_COLOCATION, CapabilityStatus.CONFLICTING),
        _finding(CapabilityName.ROOTED_OPTICAL_NETWORK),
        _finding(CapabilityName.CARRIER_NETWORK),
        _finding(CapabilityName.PROJECT_PARTICIPANTS),
    )

    plan = build_strategy_plan(report)

    assert plan.step("support_colocation").enabled is False
    assert plan.step("rooted_optical_network").enabled is False
    assert plan.step("carrier_network").enabled is False
    assert plan.step("project_participants").enabled is True
    assert "support_colocation" in plan.step("rooted_optical_network").blocked_by


def test_complete_dual_service_evidence_selects_hybrid():
    report = _report(
        _finding(CapabilityName.SUPPORT_COLOCATION),
        _finding(CapabilityName.ROOTED_OPTICAL_NETWORK),
        _finding(CapabilityName.TERMINAL_BUILDING_SERVICE, boundary="outline"),
        _finding(CapabilityName.HOMEPASS_AREA_SERVICE, areas="FAT AREA"),
    )

    plan = build_strategy_plan(report)

    assert plan.service_strategy == "hybrid"
    assert plan.executor_settings("terminal_building_service")["boundary"] == "outline"
    assert plan.executor_settings("homepass_area_service")["areas"] == "FAT AREA"


def test_executor_settings_reject_unknown_or_disabled_steps():
    plan = build_strategy_plan(_report())

    with pytest.raises(KeyError):
        plan.executor_settings("not_a_capability")
    with pytest.raises(KeyError):
        plan.executor_settings("carrier_network")


def test_plan_serialization_keeps_evidence_and_block_reasons():
    report = _report(
        _finding(CapabilityName.SUPPORT_COLOCATION, CapabilityStatus.CONFLICTING),
        _finding(CapabilityName.ROOTED_OPTICAL_NETWORK),
    )

    payload = build_strategy_plan(report).to_dict()

    assert payload["service_strategy"] == "conservative"
    rooted = next(
        item for item in payload["steps"]
        if item["step_id"] == "rooted_optical_network"
    )
    assert rooted["enabled"] is False
    assert rooted["blocked_by"] == ["support_colocation"]
    assert rooted["evidence_refs"] == ["TEST:rooted_optical_network"]
