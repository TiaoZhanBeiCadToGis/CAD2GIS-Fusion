from __future__ import annotations

import pytest

from cad2gis.review.catalog import ReviewCatalogError, load_rule_catalog
from cad2gis.review.models import ReviewFinding


FIRST_STAGE_RULES = {
    "CMP-001",
    "CMP-002",
    "CMP-003",
    "CMP-004",
    "CMP-005",
    "GEO-001",
    "GEO-002",
    "GEO-003",
    "TOP-001",
    "TOP-002",
    "TOP-003",
    "TOP-004",
    "RES-001",
    "RES-002",
    "RES-003",
    "RES-004",
    "SRC-001",
}


def _finding(feature_refs: tuple[str, ...]) -> ReviewFinding:
    return ReviewFinding.create(
        input_version="I1",
        rule_version="REVIEW-MVP-1",
        rule_id="TOP-001",
        status="FAIL",
        severity="ERROR",
        category="TOPOLOGY",
        summary="线缆末端未连接到允许节点",
        layer="CABLE",
        feature_refs=feature_refs,
        discriminator="end",
        expected={"distance_m": 0.0},
        actual={"distance_m": 2.0},
        evidence=({"source": "geometry"},),
        source_references=("internal:TOP-001",),
        remediation="将端点连接至有来源证据的节点。",
    )


def test_finding_identity_is_order_independent_and_round_trips():
    first = _finding(("CABLE:C2", "BOITE:B1"))
    second = _finding(("BOITE:B1", "CABLE:C2"))

    assert first.finding_id == second.finding_id
    assert ReviewFinding.from_record(first.to_record()) == first


def test_finding_rejects_rule_engine_pass_as_an_issue():
    with pytest.raises(ValueError, match="PASS"):
        ReviewFinding.create(
            input_version="I1",
            rule_version="REVIEW-MVP-1",
            rule_id="CMP-001",
            status="PASS",
            severity="INFO",
            category="COMPLETENESS",
            summary="输入完整",
            layer=None,
            feature_refs=(),
            discriminator="dataset",
            expected={},
            actual={},
            evidence=(),
            source_references=("internal:CMP-001",),
            remediation="无须整改。",
        )


def test_catalog_contains_exact_first_stage_rules_without_country_thresholds():
    catalog = load_rule_catalog("indonesia")

    assert {rule.rule_id for rule in catalog.rules} == FIRST_STAGE_RULES
    assert catalog.rule_version == "REVIEW-MVP-1"
    assert catalog.settings.get("pon_loss_budget_db") is None
    assert catalog.settings.get("endpoint_tolerance_m") is None


def test_catalog_rejects_unknown_profile():
    with pytest.raises(ReviewCatalogError, match="PROFILE_NOT_FOUND"):
        load_rule_catalog("unknown-country")
