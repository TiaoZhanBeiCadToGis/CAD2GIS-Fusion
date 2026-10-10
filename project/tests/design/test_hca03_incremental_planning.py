from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from types import MappingProxyType

from cad2gis.design import (
    AssistedDesignStage,
    Hca03Cohort,
    Hca03DesignObjective,
    Hca03PlannerInput,
    RuleExecutionContext,
    RuleExecutionMode,
    audit_hca03_input,
    load_engineering_rule_registry,
    normalize_hca03_demands,
    plan_hca03_incremental_options,
)
from cad2gis.survey_scenarios import (
    ProjectedSurveyScenario,
    load_survey_synthesis_policy,
    synthesize_survey_scenario,
)
from tests.survey_scenarios.test_hca03_scenarios import _hca03_like_source

PROJECT = Path(__file__).parents[2]
CONFIG = PROJECT / "config"
MVP = CONFIG / "design" / "hca03_mvp.yaml"
NOW = datetime(2026, 10, 10, 12, 0, tzinfo=timezone.utc)
RULE_DIGEST = "E" * 64


def _scenario(name: str = "minimal") -> ProjectedSurveyScenario:
    policy = load_survey_synthesis_policy(CONFIG / "survey_scenarios" / f"hca03_{name}.yaml")
    return synthesize_survey_scenario(_hca03_like_source(), policy)


def _replace_scenario(
    source: ProjectedSurveyScenario,
    *,
    public_layers=None,
    masked_fields=None,
) -> ProjectedSurveyScenario:
    return ProjectedSurveyScenario(
        scenario_id=source.scenario_id,
        profile_id=source.profile_id,
        random_seed=source.random_seed,
        public_layers=MappingProxyType(public_layers or dict(source.public_layers)),
        hidden_layers=source.hidden_layers,
        evidence=source.evidence,
        correspondences=source.correspondences,
        masked_fields=source.masked_fields if masked_fields is None else tuple(masked_fields),
        source_fingerprints=source.source_fingerprints,
        semantic_digest=source.semantic_digest,
        transformations=source.transformations,
    )


def _input(
    scenario: ProjectedSurveyScenario | None = None,
    *,
    project_id: str = "HCA03",
    mode: RuleExecutionMode = RuleExecutionMode.SCENARIO,
    roles: tuple[str, ...] = ("SURVEY_INPUT",),
) -> Hca03PlannerInput:
    return Hca03PlannerInput.from_scenario(
        scenario or _scenario(),
        project_id=project_id,
        execution_mode=mode,
        public_source_roles=roles,
    )


def _codes(result) -> set[str]:
    return {item.code for item in result.findings}


def _plan(scenario: ProjectedSurveyScenario | None = None):
    planner_input = _input(scenario)
    audit = audit_hca03_input(planner_input, rule_digest=RULE_DIGEST, generated_at=NOW)
    demand = normalize_hca03_demands(
        planner_input,
        audit.stage_run,
        rule_digest=RULE_DIGEST,
        generated_at=NOW,
    )
    context = RuleExecutionContext(
        mode=RuleExecutionMode.SCENARIO,
        profile_id="MOROCCO_OBSERVED",
        project_id="HCA03",
        scenario_id="hca03_mvp_v1",
    )
    registry = load_engineering_rule_registry(
        CONFIG / "engineering_rules" / "base.yaml",
        CONFIG / "engineering_rules" / "research" / "morocco_observed.yaml",
        execution_context=context,
    )
    options = plan_hca03_incremental_options(
        planner_input,
        demand,
        registry=registry,
        execution_context=context,
        config_path=MVP,
        generated_at=NOW,
    )
    return planner_input, audit, demand, options


def test_hca03_public_input_audit_uses_status_only_and_conserves_demand() -> None:
    result = audit_hca03_input(_input(), rule_digest=RULE_DIGEST, generated_at=NOW)

    assert result.stage_run.stage is AssistedDesignStage.INPUT_AUDIT
    assert result.stage_run.blocked_reason_codes == ()
    assert result.report.metrics["site_count"] == 1
    assert result.report.metrics["imb_count"] == 105
    assert result.report.metrics["demand_total"] == 776
    assert result.report.metrics["frozen_count"] == 66
    assert result.report.metrics["frozen_demand"] == 484
    assert result.report.metrics["target_count"] == 39
    assert result.report.metrics["target_demand"] == 292


def test_hca03_audit_blocks_wrong_scope_mode_unmasked_answers_and_hidden_roles() -> None:
    source = _scenario()
    layers = {name: frame.copy(deep=True) for name, frame in source.public_layers.items()}
    layers["IMB"].at[layers["IMB"].index[0], "BPE_CODE"] = "PBO-SECRET"
    unmasked = _replace_scenario(source, public_layers=layers)

    results = (
        audit_hca03_input(_input(project_id="HCA02"), rule_digest=RULE_DIGEST, generated_at=NOW),
        audit_hca03_input(
            _input(mode=RuleExecutionMode.FORMAL), rule_digest=RULE_DIGEST, generated_at=NOW
        ),
        audit_hca03_input(_input(unmasked), rule_digest=RULE_DIGEST, generated_at=NOW),
        audit_hca03_input(
            _input(roles=("SURVEY_INPUT", "HIDDEN_TRUTH")),
            rule_digest=RULE_DIGEST,
            generated_at=NOW,
        ),
    )

    assert "PROJECT_SCOPE_INVALID" in _codes(results[0])
    assert "EXECUTION_MODE_NOT_ALLOWED" in _codes(results[1])
    assert "ANSWER_FIELD_NOT_MASKED" in _codes(results[2])
    assert "HIDDEN_TRUTH_LEAK_DETECTED" in _codes(results[3])
    assert all(item.stage_run.blocked_reason_codes for item in results)


def test_hca03_audit_requires_explicit_bpe_code_mask_declaration() -> None:
    source = _scenario()
    undeclared = _replace_scenario(source, masked_fields=())

    result = audit_hca03_input(
        _input(undeclared),
        rule_digest=RULE_DIGEST,
        generated_at=NOW,
    )

    assert "ANSWER_FIELD_MASK_DECLARATION_MISSING" in _codes(result)
    assert result.stage_run.blocked_reason_codes


def test_hca03_demand_normalization_rejects_unknown_or_changed_baseline() -> None:
    source = _scenario()
    layers = {name: frame.copy(deep=True) for name, frame in source.public_layers.items()}
    target_index = layers["IMB"].index[layers["IMB"]["STATUT"].eq("EN PROJET")][0]
    layers["IMB"].at[target_index, "NB_LOC_TOT"] = None
    changed = _replace_scenario(source, public_layers=layers)
    planner_input = _input(changed)
    audit = audit_hca03_input(planner_input, rule_digest=RULE_DIGEST, generated_at=NOW)

    result = normalize_hca03_demands(
        planner_input,
        audit.stage_run,
        rule_digest=RULE_DIGEST,
        generated_at=NOW,
    )

    assert "DEMAND_UNKNOWN" in _codes(result)
    assert "HCA03_DEMAND_TOTAL_MISMATCH" in _codes(result)
    assert result.stage_run.blocked_reason_codes


def test_hca03_normalization_selects_39_public_planned_buildings_not_nr() -> None:
    planner_input = _input()
    audit = audit_hca03_input(planner_input, rule_digest=RULE_DIGEST, generated_at=NOW)

    result = normalize_hca03_demands(
        planner_input,
        audit.stage_run,
        rule_digest=RULE_DIGEST,
        generated_at=NOW,
    )

    assert len(result.all_demands) == 105
    assert len(result.frozen_demands) == 66
    assert len(result.target_demands) == 39
    assert sum(item.total_demand or 0 for item in result.target_demands) == 292
    assert {item.cohort for item in result.frozen_demands} == {Hca03Cohort.FROZEN}
    assert {item.cohort for item in result.target_demands} == {Hca03Cohort.TARGET}
    assert all(item.building_type == "IMMEUBLE COLLECTIF" for item in result.target_demands)


def test_hca03_two_options_cover_every_target_and_keep_relation_roles_distinct() -> None:
    _, _, demand, options = _plan()
    target_ids = {f"IMB:{item.premise_id}" for item in demand.target_demands}
    by_objective = {item.objective: item for item in options}

    assert set(by_objective) == set(Hca03DesignObjective)
    for option in options:
        pbo = [
            item
            for item in option.candidate_objects
            if item.feature_type == "BOITE" and item.attributes["TYPE"] == "PBO"
        ]
        services = [
            item for item in option.candidate_relations if item.relation_type == "SERVES_PREMISE"
        ]
        assert len(pbo) == 39
        assert {item.attributes["allocated_demand"] for item in pbo} == {4, 8}
        assert {item.target_object_id for item in services} == target_ids
        assert len(services) == 39
        assert option.metrics["target_count"] == 39
        assert option.metrics["target_demand"] == 292
        assert option.metrics["construction_grade"] is False

    direct = by_objective[Hca03DesignObjective.DIRECT_ATTACHMENT]
    indoor = by_objective[Hca03DesignObjective.INDOOR_PTECH]
    assert sum(item.feature_type == "PTECH" for item in direct.candidate_objects) == 0
    assert sum(item.feature_type == "INFRASTRUCTURE" for item in direct.candidate_objects) == 0
    assert sum(item.relation_type == "MOUNTED_ON_IMB" for item in direct.candidate_relations) == 39
    assert sum(item.feature_type == "PTECH" for item in indoor.candidate_objects) == 39
    assert sum(item.feature_type == "INFRASTRUCTURE" for item in indoor.candidate_objects) == 39
    assert sum(item.relation_type == "MOUNTED_ON_PTECH" for item in indoor.candidate_relations) == 39
    assert sum(item.relation_type == "BUILDING_ACCESS" for item in indoor.candidate_relations) == 39


def test_hca03_planning_is_stable_under_row_order_and_does_not_mutate_resources() -> None:
    original = _scenario("reuse")
    shuffled_layers = {
        name: frame.sample(frac=1.0, random_state=77) if len(frame) else frame.copy(deep=True)
        for name, frame in original.public_layers.items()
    }
    shuffled = _replace_scenario(original, public_layers=shuffled_layers)
    planner_input, _, _, left = _plan(original)
    snapshots = {
        layer: planner_input.public_layers[layer].copy(deep=True)
        for layer in ("BOITE", "PTECH", "CABLE", "INFRASTRUCTURE")
    }
    _, _, _, right = _plan(shuffled)

    assert [item.objective for item in left] == [item.objective for item in right]
    assert [
        sorted(candidate.candidate_id for candidate in item.candidate_objects) for item in left
    ] == [
        sorted(candidate.candidate_id for candidate in item.candidate_objects) for item in right
    ]
    assert [dict(item.metrics) for item in left] == [dict(item.metrics) for item in right]
    for layer, before in snapshots.items():
        assert planner_input.public_layers[layer].equals(before)
