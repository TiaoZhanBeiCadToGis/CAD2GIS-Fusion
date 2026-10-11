from __future__ import annotations

from datetime import datetime, timezone
from types import MappingProxyType

import geopandas as gpd
import pandas as pd
from shapely.geometry import Point

from cad2gis.design import (
    AssistedDesignStage,
    Hca02Cohort,
    Hca02PlannerInput,
    RuleExecutionMode,
    audit_hca02_input,
    normalize_hca02_incremental_demands,
)
from cad2gis.survey_scenarios import ProjectedSurveyScenario
from scripts.freeze_design_input import BUSINESS_LAYERS

NOW = datetime(2026, 10, 10, 12, 0, tzinfo=timezone.utc)
RULE_DIGEST = "A" * 64


def _empty(crs: str = "EPSG:4326") -> gpd.GeoDataFrame:
    return gpd.GeoDataFrame(
        {"CODE": pd.Series(dtype="object")},
        geometry=gpd.GeoSeries([], crs=crs),
        crs=crs,
    )


def _scenario(
    *,
    bpe_value: str | None = None,
    extra_layer: str | None = None,
    crs: str | None = "EPSG:4326",
    masked_fields: tuple[str, ...] = ("IMB.BPE_CODE",),
) -> ProjectedSurveyScenario:
    deployed_demands = [1] * 34 + [8] * 19 + [24, 40]
    planned_demands = [1] * 16 + [8] * 29
    demands = deployed_demands + planned_demands
    statuses = ["DEPLOYE"] * 55 + ["EN PROJET"] * 45
    types = (
        ["VILLA"] * 34
        + ["IMMEUBLE COLLECTIF"] * 21
        + ["VILLA"] * 16
        + ["IMMEUBLE COLLECTIF"] * 29
    )
    layers = {layer: _empty(crs or "EPSG:4326") for layer in BUSINESS_LAYERS}
    layers["SITE"] = gpd.GeoDataFrame(
        {"CODE": ["BRD02-HCA02"], "TYPE": ["PM"], "STATUT": ["DEPLOYE"]},
        geometry=[Point(-7.5842, 33.2768)],
        crs=crs,
    )
    layers["IMB"] = gpd.GeoDataFrame(
        {
            "CODE": [f"BRD02-HCA02-BAT-{index:04d}" for index in range(1, 101)],
            "TYPE_BATIM": types,
            "TYPE_CLIEN": ["PRIVE"] * 100,
            "NB_LOC_RES": demands,
            "NB_LOC_PRO": [0] * 100,
            "NB_LOC_TOT": demands,
            "NB_ETAGE": [1 if kind == "VILLA" else 4 for kind in types],
            "COL_MONTAN": ["OUI"] * 100,
            "SOUS_SOL": ["NON"] * 100,
            "SOUS_SOL_C": ["NON"] * 100,
            "RACCORDEME": [
                "SOUTERRAIN" if kind == "VILLA" else "COLONNE MONTANTE" for kind in types
            ],
            "STATUT": statuses,
            "BPE_CODE": [bpe_value] * 100,
        },
        geometry=[
            Point(-7.584 + (index % 20) / 10000, 33.277 + (index // 20) / 10000)
            for index in range(100)
        ],
        crs=crs,
    )
    if extra_layer:
        layers[extra_layer] = gpd.GeoDataFrame(
            {"CODE": [f"SECRET-{extra_layer}"]},
            geometry=[Point(-7.584, 33.277)],
            crs=crs,
        )
    hidden = {layer: frame.iloc[0:0].copy() for layer, frame in layers.items()}
    return ProjectedSurveyScenario(
        scenario_id="hca02_minimal_v1",
        profile_id="hca02_incremental_access",
        random_seed=401,
        public_layers=MappingProxyType(layers),
        hidden_layers=MappingProxyType(hidden),
        evidence=(),
        correspondences=(),
        masked_fields=masked_fields,
        source_fingerprints=MappingProxyType({"public-survey": "B" * 64}),
        semantic_digest="C" * 64,
        transformations=(),
    )


def _input(
    scenario: ProjectedSurveyScenario | None = None,
    *,
    project_id: str = "HCA02",
    mode: RuleExecutionMode = RuleExecutionMode.RESEARCH,
    source_roles: tuple[str, ...] = ("SURVEY_INPUT",),
) -> Hca02PlannerInput:
    return Hca02PlannerInput.from_scenario(
        scenario or _scenario(),
        project_id=project_id,
        execution_mode=mode,
        public_source_roles=source_roles,
    )


def _codes(result) -> set[str]:
    return {item.code for item in result.findings}


def test_valid_hca02_input_audit_reports_frozen_and_incremental_baselines() -> None:
    result = audit_hca02_input(_input(), rule_digest=RULE_DIGEST, generated_at=NOW)

    assert result.stage_run.stage is AssistedDesignStage.INPUT_AUDIT
    assert result.stage_run.blocked_reason_codes == ()
    assert result.report.metrics["site_count"] == 1
    assert result.report.metrics["imb_count"] == 100
    assert result.report.metrics["demand_total"] == 498
    assert result.report.metrics["frozen_count"] == 55
    assert result.report.metrics["frozen_demand"] == 250
    assert result.report.metrics["target_count"] == 45
    assert result.report.metrics["target_demand"] == 248


def test_audit_blocks_scope_mode_answer_and_hidden_truth_leaks() -> None:
    wrong_project = audit_hca02_input(
        _input(project_id="HCA03"), rule_digest=RULE_DIGEST, generated_at=NOW
    )
    formal = audit_hca02_input(
        _input(mode=RuleExecutionMode.FORMAL), rule_digest=RULE_DIGEST, generated_at=NOW
    )
    answer = audit_hca02_input(
        _input(_scenario(bpe_value="PBO-SECRET")), rule_digest=RULE_DIGEST, generated_at=NOW
    )
    hidden = audit_hca02_input(
        _input(source_roles=("SURVEY_INPUT", "HIDDEN_TRUTH")),
        rule_digest=RULE_DIGEST,
        generated_at=NOW,
    )

    assert "PROJECT_SCOPE_INVALID" in _codes(wrong_project)
    assert "EXECUTION_MODE_NOT_ALLOWED" in _codes(formal)
    assert "ANSWER_FIELD_NOT_MASKED" in _codes(answer)
    assert "HIDDEN_TRUTH_LEAK_DETECTED" in _codes(hidden)
    assert all(result.stage_run.blocked_reason_codes for result in (wrong_project, formal, answer, hidden))


def test_audit_requires_explicit_bpe_code_mask_declaration() -> None:
    result = audit_hca02_input(
        _input(_scenario(masked_fields=())),
        rule_digest=RULE_DIGEST,
        generated_at=NOW,
    )

    assert "ANSWER_FIELD_MASK_DECLARATION_MISSING" in _codes(result)
    assert result.stage_run.blocked_reason_codes


def test_audit_reports_duplicate_public_resource_codes_without_auto_renaming() -> None:
    scenario = _scenario(extra_layer="PTECH")
    frame = scenario.public_layers["PTECH"]
    frame.loc[1, "CODE"] = "SECRET-PTECH"
    frame.loc[1, "geometry"] = Point(-7.5839, 33.277)

    result = audit_hca02_input(_input(scenario), rule_digest=RULE_DIGEST, generated_at=NOW)

    duplicate = next(item for item in result.findings if item.code == "RESOURCE_CODE_DUPLICATE")
    assert duplicate.object_ref == "PTECH:SECRET-PTECH"
    assert duplicate.blocking is False
    assert result.report.metrics["duplicate_resource_code_count"] == 1


def test_audit_blocks_invalid_status_partition_and_changed_baseline() -> None:
    scenario = _scenario()
    scenario.public_layers["IMB"].at[0, "STATUT"] = "UNKNOWN"
    scenario.public_layers["IMB"].at[99, "NB_LOC_RES"] = 9
    scenario.public_layers["IMB"].at[99, "NB_LOC_TOT"] = 9

    result = audit_hca02_input(_input(scenario), rule_digest=RULE_DIGEST, generated_at=NOW)

    assert "COHORT_STATUS_INVALID" in _codes(result)
    assert "HCA02_DEMAND_TOTAL_MISMATCH" in _codes(result)
    assert "HCA02_INCREMENTAL_BASELINE_MISMATCH" in _codes(result)


def test_normalization_preserves_all_demands_and_selects_only_public_planned_cohort() -> None:
    planner_input = _input()
    audit = audit_hca02_input(planner_input, rule_digest=RULE_DIGEST, generated_at=NOW)

    result = normalize_hca02_incremental_demands(
        planner_input,
        audit.stage_run,
        rule_digest=RULE_DIGEST,
        generated_at=NOW,
    )

    assert result.stage_run.stage is AssistedDesignStage.DEMAND_NORMALIZATION
    assert len(result.all_demands) == 100
    assert len(result.frozen_demands) == 55
    assert len(result.target_demands) == 45
    assert sum(item.total_demand or 0 for item in result.all_demands) == 498
    assert sum(item.total_demand or 0 for item in result.frozen_demands) == 250
    assert sum(item.total_demand or 0 for item in result.target_demands) == 248
    assert {item.cohort for item in result.frozen_demands} == {Hca02Cohort.FROZEN}
    assert {item.cohort for item in result.target_demands} == {Hca02Cohort.TARGET}
    assert sum(item.building_type == "IMMEUBLE COLLECTIF" for item in result.target_demands) == 29
    assert sum(item.building_type == "VILLA" for item in result.target_demands) == 16


def test_unknown_target_demand_remains_unknown_and_blocks_candidate_stages() -> None:
    scenario = _scenario()
    scenario.public_layers["IMB"].at[55, "NB_LOC_TOT"] = None
    planner_input = _input(scenario)
    audit = audit_hca02_input(planner_input, rule_digest=RULE_DIGEST, generated_at=NOW)

    result = normalize_hca02_incremental_demands(
        planner_input,
        audit.stage_run,
        rule_digest=RULE_DIGEST,
        generated_at=NOW,
    )

    target = next(item for item in result.target_demands if item.premise_id.endswith("0056"))
    assert target.total_demand is None
    assert "NB_LOC_TOT" in target.unknown_fields
    assert "DEMAND_UNKNOWN" in _codes(result)
    assert result.stage_run.blocked_reason_codes == ("DEMAND_UNKNOWN",)


def test_unsupported_target_building_type_blocks_candidate_stages() -> None:
    scenario = _scenario()
    scenario.public_layers["IMB"].at[55, "TYPE_BATIM"] = "UNKNOWN"
    planner_input = _input(scenario)
    audit = audit_hca02_input(planner_input, rule_digest=RULE_DIGEST, generated_at=NOW)

    result = normalize_hca02_incremental_demands(
        planner_input,
        audit.stage_run,
        rule_digest=RULE_DIGEST,
        generated_at=NOW,
    )

    assert "BUILDING_TYPE_UNSUPPORTED" in _codes(result)
    assert result.stage_run.blocked_reason_codes == ("BUILDING_TYPE_UNSUPPORTED",)


def test_changed_valid_demand_baseline_is_rechecked_and_blocks_candidate_stages() -> None:
    scenario = _scenario()
    scenario.public_layers["IMB"].at[99, "NB_LOC_RES"] = 9
    scenario.public_layers["IMB"].at[99, "NB_LOC_TOT"] = 9
    planner_input = _input(scenario)
    audit = audit_hca02_input(planner_input, rule_digest=RULE_DIGEST, generated_at=NOW)

    result = normalize_hca02_incremental_demands(
        planner_input,
        audit.stage_run,
        rule_digest=RULE_DIGEST,
        generated_at=NOW,
    )

    assert "HCA02_DEMAND_TOTAL_MISMATCH" in _codes(result)
    assert "HCA02_INCREMENTAL_BASELINE_MISMATCH" in _codes(result)
    assert result.stage_run.blocked_reason_codes


def test_non_demand_audit_blocker_stops_normalization() -> None:
    planner_input = _input(_scenario(bpe_value="PBO-SECRET"))
    audit = audit_hca02_input(planner_input, rule_digest=RULE_DIGEST, generated_at=NOW)

    result = normalize_hca02_incremental_demands(
        planner_input,
        audit.stage_run,
        rule_digest=RULE_DIGEST,
        generated_at=NOW,
    )

    assert result.all_demands == ()
    assert result.stage_run.blocked_reason_codes == ("UPSTREAM_BLOCKED",)
