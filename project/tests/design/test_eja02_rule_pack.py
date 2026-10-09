from __future__ import annotations

from pathlib import Path

import yaml
from cad2gis.design import (
    RuleAuthorityLevel,
    RuleEvidenceClass,
    RuleExecutionContext,
    RuleExecutionMode,
    load_engineering_rule_registry,
)

CONFIG = Path(__file__).parents[2] / "config"
BASE = CONFIG / "engineering_rules" / "base.yaml"
MOROCCO = CONFIG / "engineering_rules" / "research" / "morocco_observed.yaml"
SHARED = CONFIG / "engineering_rules" / "research" / "shared_telecom_principles.yaml"
EVIDENCE = CONFIG / "engineering_evidence" / "morocco_templates.yaml"
MVP = CONFIG / "design" / "eja02_mvp.yaml"


def _active(context: RuleExecutionContext):
    registry = load_engineering_rule_registry(BASE, MOROCCO, execution_context=context)
    return registry, {
        rule.rule_id: rule
        for rule in registry.active_rules(execution_context=context)
    }


def test_eja02_per_building_pbo_rule_is_research_derived_and_has_no_truth_mapping() -> None:
    context = RuleExecutionContext(
        mode=RuleExecutionMode.RESEARCH,
        profile_id="MOROCCO_OBSERVED",
        project_id="EJA02-MRJ02",
    )
    _, active = _active(context)

    rule = active["MRC-EJA02-PBO-PER-BUILDING-001"]
    assert rule.evidence_class is RuleEvidenceClass.DERIVED_RULE
    assert rule.authority_level is RuleAuthorityLevel.RESEARCH_VALIDATED
    assert rule.dependencies == ("MRC-EJA02-PBO12-001",)
    assert dict(rule.parameters) == {
        "capacity_rule_ref": "MRC-EJA02-PBO12-001",
        "demand_field": "IMB.NB_LOC_TOT",
        "formula": "CEIL(DEMAND/CAPACITY)",
        "output_unit": "UNCONFIRMED_PRODUCT_SERVICE_UNITS",
    }
    serialized = repr(rule)
    assert "PBO-EJA02" not in serialized
    assert "BPE_CODE" not in serialized


def test_eja02_bpe144_is_an_observation_not_a_confirmed_product_constraint() -> None:
    context = RuleExecutionContext(
        mode=RuleExecutionMode.RESEARCH,
        profile_id="MOROCCO_OBSERVED",
        project_id="EJA02-MRJ02",
    )
    _, active = _active(context)

    rule = active["MRC-EJA02-BPE144-OBS-001"]
    assert rule.evidence_class is RuleEvidenceClass.SOURCE_FACT
    assert dict(rule.parameters) == {
        "formal_product_confirmed": False,
        "observed_capacity": 144,
        "observed_count": 15,
        "unit_compatibility_confirmed": False,
    }

    corpus = yaml.safe_load(EVIDENCE.read_text(encoding="utf-8"))
    observations = {item["observation_id"]: item for item in corpus["observations"]}
    assert observations["EJA02-BPE144-DISTRIBUTION"]["value"] == {
        "capacity": 144,
        "count": 15,
    }
    assert observations["EJA02-PBO12-DISTRIBUTION"]["value"] == {
        "capacity": 12,
        "count": 93,
    }


def test_authority_modes_keep_research_and_test_assumptions_separate() -> None:
    formal_context = RuleExecutionContext(
        profile_id="MOROCCO_OBSERVED",
        project_id="EJA02-MRJ02",
        scenario_id="eja02_mvp_v1",
    )
    _, formal = _active(formal_context)
    assert not any(rule_id.startswith("MRC-EJA02-") for rule_id in formal)

    research_context = RuleExecutionContext(
        mode=RuleExecutionMode.RESEARCH,
        profile_id="MOROCCO_OBSERVED",
        project_id="EJA02-MRJ02",
    )
    _, research = _active(research_context)
    assert "MRC-EJA02-PBO-PER-BUILDING-001" in research
    assert not any(rule.authority_level is RuleAuthorityLevel.TEST_ONLY for rule in research.values())

    scenario_context = RuleExecutionContext(
        mode=RuleExecutionMode.SCENARIO,
        profile_id="MOROCCO_OBSERVED",
        project_id="EJA02-MRJ02",
        scenario_id="eja02_mvp_v1",
    )
    _, scenario = _active(scenario_context)
    assert {
        "MRC-EJA02-BPE-SEARCH-TEST-001",
        "MRC-EJA02-BPE-BRANCH-TEST-001",
        "MRC-EJA02-RELATIVE-COST-TEST-001",
    } <= set(scenario)
    assert all(
        scenario[rule_id].authority_level is RuleAuthorityLevel.TEST_ONLY
        for rule_id in scenario
        if rule_id.startswith("MRC-EJA02-") and "-TEST-" in rule_id
    )


def test_eja02_uses_portable_shared_principles_but_not_german_operator_rules() -> None:
    context = RuleExecutionContext(
        mode=RuleExecutionMode.RESEARCH,
        profile_id="MOROCCO_OBSERVED",
        project_id="EJA02-MRJ02",
    )
    registry = load_engineering_rule_registry(BASE, SHARED, execution_context=context)
    active = {rule.rule_id for rule in registry.active_rules(execution_context=context)}

    assert {
        "SHARED-CAPACITY-CONSERVATION-001",
        "SHARED-ROOTED-CONNECTIVITY-001",
        "SHARED-REUSE-BEFORE-NEWBUILD-001",
    } <= active
    assert not any(rule_id.startswith("DE-TELEKOM-") for rule_id in active)


def test_eja02_mvp_config_declares_three_objectives_metrics_and_rule_refs() -> None:
    config = yaml.safe_load(MVP.read_text(encoding="utf-8"))

    assert config["schema_version"] == "1.0"
    assert config["config_id"] == "eja02_mvp_v1"
    assert config["random_seed"] == 3302
    assert [item["objective_id"] for item in config["aggregation_objectives"]] == [
        "BALANCED_CAPACITY",
        "FEWER_AGGREGATORS",
        "CARRIER_AWARE",
    ]
    assert set(config["test_assumption_rule_refs"]) == {
        "MRC-EJA02-BPE-SEARCH-TEST-001",
        "MRC-EJA02-BPE-BRANCH-TEST-001",
        "MRC-EJA02-RELATIVE-COST-TEST-001",
    }
    assert {
        "DEMAND_CONSERVATION",
        "PBO_CAPACITY_COMPLIANCE",
        "ROOT_REACHABILITY",
        "AGGREGATOR_LOAD_VARIANCE",
        "CARRIER_EVIDENCE_COVERAGE",
    } <= set(config["verifiable_metrics"])
    serialized = repr(config)
    assert "PBO-EJA02" not in serialized
    assert "BPE-EJA02" not in serialized
