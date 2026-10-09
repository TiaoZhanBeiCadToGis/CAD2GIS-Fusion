from __future__ import annotations

from pathlib import Path

from cad2gis.design import (
    RuleAuthorityLevel,
    RuleExecutionContext,
    RuleExecutionMode,
    load_engineering_rule_registry,
)

CONFIG_ROOT = Path(__file__).parents[2] / "config" / "engineering_rules"
BASE = CONFIG_ROOT / "base.yaml"


def _research_rules(pack: str, *, profile: str, project: str | None = None):
    context = RuleExecutionContext(
        mode=RuleExecutionMode.RESEARCH,
        profile_id=profile,
        project_id=project,
    )
    registry = load_engineering_rule_registry(
        BASE,
        CONFIG_ROOT / pack,
        execution_context=context,
    )
    return registry, {rule.rule_id for rule in registry.active_rules(execution_context=context)}


def test_morocco_pack_applies_common_rules_and_only_matching_project_rules():
    expected = {
        "EJA02-MRJ02": {
            "MRC-EJA02-TREE-001",
            "MRC-EJA02-PBO12-001",
            "MRC-EJA02-ACCESS-LAYERS-001",
        },
        "HCA02": {
            "MRC-HCA02-MIXED-ACCESS-001",
            "MRC-HCA02-INCREMENTAL-001",
            "MRC-HCA02-PBO8-001",
        },
        "HCA03": {
            "MRC-HCA03-DIRECT-ATTACH-001",
            "MRC-HCA03-ANOMALY-001",
            "MRC-HCA03-PBO8-001",
            "MRC-HCA03-INCREMENTAL-001",
        },
    }
    common = {
        "MRC-BPE-CODE-MASK-001",
        "MRC-CARRIER-SEPARATION-001",
        "MRC-EXACT-RELATION-EVIDENCE-001",
        "MRC-UNKNOWN-STATE-001",
    }

    for project, project_rules in expected.items():
        _, active = _research_rules(
            "research/morocco_observed.yaml",
            profile="MOROCCO_OBSERVED",
            project=project,
        )
        assert common | project_rules <= active
        assert not set().union(*(value for key, value in expected.items() if key != project)) & active

    _, other = _research_rules(
        "research/morocco_observed.yaml",
        profile="MOROCCO_OBSERVED",
        project="OTHER-MOROCCO",
    )
    assert common <= other
    assert not set().union(*expected.values()) & other


def test_telekom_operator_rules_are_never_executable_in_morocco():
    registry, active = _research_rules(
        "reference/telekom_ztv21.yaml",
        profile="TELEKOM_DREIEICH",
        project="DREIEICH_MITTE_HANDWERK",
    )

    operator_rules = {
        rule.rule_id for rule in registry.rules if rule.rule_id.startswith("DE-TELEKOM-")
    }
    assert operator_rules == {
        "DE-TELEKOM-CONSTRUCTION-001",
        "DE-TELEKOM-PRODUCT-001",
        "DE-TELEKOM-SPLIT-001",
    }
    assert not operator_rules & active
    assert all(
        rule.authority_level is RuleAuthorityLevel.REFERENCE_ONLY
        for rule in registry.rules
        if rule.rule_id.startswith("DE-TELEKOM-")
    )


def test_shared_derived_principles_activate_cross_country_without_operator_rule():
    _, morocco = _research_rules(
        "research/shared_telecom_principles.yaml",
        profile="MOROCCO_OBSERVED",
        project="HCA03",
    )
    _, germany = _research_rules(
        "research/shared_telecom_principles.yaml",
        profile="TELEKOM_DREIEICH",
        project="DREIEICH_MITTE_HANDWERK",
    )

    expected = {
        "SHARED-CAPACITY-CONSERVATION-001",
        "SHARED-UNIQUE-FIBRE-PORT-001",
        "SHARED-ROOTED-CONNECTIVITY-001",
        "SHARED-REUSE-BEFORE-NEWBUILD-001",
        "SHARED-CROSSING-OWNERSHIP-EVIDENCE-001",
    }
    assert expected <= morocco
    assert expected <= germany
    assert not any(rule_id.startswith("DE-TELEKOM-") for rule_id in morocco | germany)


def test_formal_mode_excludes_all_unpromoted_research_principles():
    context = RuleExecutionContext(profile_id="MOROCCO_OBSERVED", project_id="HCA02")
    registry = load_engineering_rule_registry(
        BASE,
        CONFIG_ROOT / "research" / "shared_telecom_principles.yaml",
        execution_context=context,
    )

    assert not {
        rule.rule_id
        for rule in registry.active_rules(execution_context=context)
        if rule.rule_id.startswith("SHARED-")
    }
