from __future__ import annotations

import pytest
from cad2gis.design.rule_authority import (
    RuleAuthorityLevel,
    RuleExecutionContext,
    RuleExecutionMode,
    RulePromotionRecord,
    authority_is_allowed,
)


def test_default_execution_context_allows_only_formal_engineering_rules():
    context = RuleExecutionContext()

    assert context.mode is RuleExecutionMode.FORMAL
    assert authority_is_allowed(RuleAuthorityLevel.FORMAL_ENGINEERING, context)
    assert not authority_is_allowed(RuleAuthorityLevel.RESEARCH_VALIDATED, context)
    assert not authority_is_allowed(RuleAuthorityLevel.TEST_ONLY, context)
    assert not authority_is_allowed(RuleAuthorityLevel.REFERENCE_ONLY, context)


def test_research_context_allows_formal_and_research_but_not_test_or_reference():
    context = RuleExecutionContext(mode=RuleExecutionMode.RESEARCH)

    assert authority_is_allowed(RuleAuthorityLevel.FORMAL_ENGINEERING, context)
    assert authority_is_allowed(RuleAuthorityLevel.RESEARCH_VALIDATED, context)
    assert not authority_is_allowed(RuleAuthorityLevel.TEST_ONLY, context)
    assert not authority_is_allowed(RuleAuthorityLevel.REFERENCE_ONLY, context)


def test_scenario_context_requires_identity_and_allows_test_rules():
    with pytest.raises(ValueError, match="scenario_id"):
        RuleExecutionContext(mode=RuleExecutionMode.SCENARIO)

    context = RuleExecutionContext(
        mode=RuleExecutionMode.SCENARIO,
        profile_id="MOROCCO",
        project_id="EJA02-MRJ02",
        scenario_id="EJA02-MINIMAL",
    )

    assert context.scope_context() == {
        "PROFILE": "MOROCCO",
        "PROJECT": "EJA02-MRJ02",
        "SCENARIO": "EJA02-MINIMAL",
    }
    assert authority_is_allowed(RuleAuthorityLevel.FORMAL_ENGINEERING, context)
    assert authority_is_allowed(RuleAuthorityLevel.RESEARCH_VALIDATED, context)
    assert authority_is_allowed(RuleAuthorityLevel.TEST_ONLY, context)
    assert not authority_is_allowed(RuleAuthorityLevel.REFERENCE_ONLY, context)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("profile_id", " "),
        ("project_id", "\t"),
        ("drawing_id", "\n"),
        ("scenario_id", ""),
    ],
)
def test_execution_context_rejects_blank_supplied_scope_identity(field, value):
    with pytest.raises(ValueError, match=field):
        RuleExecutionContext(**{field: value})


def test_promotion_record_normalizes_and_serializes_deterministically():
    record = RulePromotionRecord(
        promotion_id=" promote-001 ",
        source_rule_ref=" rule-a@1.0.0 ",
        promoted_rule_ref=" rule-a@2.0.0 ",
        decision=" approved ",
        approved_by=" reviewer-7 ",
        approved_role=" chief designer ",
        approved_at="2026-09-29T10:30:00+08:00",
        scope_type=" project ",
        scope_ref=" hca02 ",
        evidence_refs=(" SPEC-1 ", "CATALOG-2"),
        validation_refs=(" TEST:CAPACITY ", "REPORT:TOPOLOGY"),
        notes=" verified ",
    )

    assert record.promotion_id == "PROMOTE-001"
    assert record.source_rule_ref == "RULE-A@1.0.0"
    assert record.promoted_rule_ref == "RULE-A@2.0.0"
    assert record.approved_at.isoformat() == "2026-09-29T10:30:00+08:00"
    assert record.evidence_refs == ("CATALOG-2", "SPEC-1")
    assert record.to_dict()["approved_role"] == "CHIEF DESIGNER"


@pytest.mark.parametrize(
    ("updates", "match"),
    [
        ({"approved_by": " "}, "approved_by"),
        ({"approved_role": ""}, "approved_role"),
        ({"scope_ref": "\t"}, "scope_ref"),
        ({"evidence_refs": ()}, "evidence_refs"),
        ({"validation_refs": ()}, "validation_refs"),
        ({"approved_at": "2026-09-29T10:30:00"}, "timezone"),
    ],
)
def test_promotion_record_rejects_incomplete_approval(updates, match):
    values = {
        "promotion_id": "PROMOTE-001",
        "source_rule_ref": "RULE-A@1.0.0",
        "promoted_rule_ref": "RULE-A@2.0.0",
        "decision": "APPROVED",
        "approved_by": "REVIEWER-7",
        "approved_role": "CHIEF DESIGNER",
        "approved_at": "2026-09-29T10:30:00+08:00",
        "scope_type": "PROJECT",
        "scope_ref": "HCA02",
        "evidence_refs": ("SPEC-1",),
        "validation_refs": ("TEST:CAPACITY",),
        "notes": None,
    }
    values.update(updates)

    with pytest.raises(ValueError, match=match):
        RulePromotionRecord(**values)
