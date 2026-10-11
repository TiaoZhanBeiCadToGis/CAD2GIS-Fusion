from __future__ import annotations

from datetime import datetime, timezone
from types import MappingProxyType

import geopandas as gpd
import pandas as pd
from shapely.geometry import Point

from cad2gis.design import (
    AssistedDesignStage,
    Eja02PlannerInput,
    RuleExecutionMode,
    StageFindingSeverity,
    audit_eja02_input,
    normalize_eja02_demands,
)
from cad2gis.survey_scenarios import ProjectedSurveyScenario
from scripts.freeze_design_input import BUSINESS_LAYERS

NOW = datetime(2026, 9, 30, 12, 0, tzinfo=timezone.utc)
RULE_DIGEST = "A" * 64


def _empty(crs="EPSG:4326"):
    return gpd.GeoDataFrame(
        {"CODE": pd.Series(dtype="object")},
        geometry=gpd.GeoSeries([], crs=crs),
        crs=crs,
    )


def _scenario(
    *,
    bpe_value=None,
    crs="EPSG:4326",
    extra_layer=None,
    masked_fields=("IMB.BPE_CODE",),
) -> ProjectedSurveyScenario:
    demands = [16] * 19 + [20] * 18 + [14] * 8 + [18, 10]
    layers = {layer: _empty(crs) for layer in BUSINESS_LAYERS}
    layers["SITE"] = gpd.GeoDataFrame(
        {"CODE": ["EJA02-MRJ02"], "TYPE": ["PM"]},
        geometry=[Point(-8.5337, 33.2280)],
        crs=crs,
    )
    layers["IMB"] = gpd.GeoDataFrame(
        {
            "CODE": [f"EJA02-MRJ02-BAT-{index:05d}" for index in range(1, 48)],
            "TYPE_BATIM": ["IMMEUBLE"] * 47,
            "TYPE_CLIEN": ["RESIDENTIEL"] * 47,
            "NB_LOC_RES": demands,
            "NB_LOC_PRO": [0] * 47,
            "NB_LOC_TOT": demands,
            "NB_ETAGE": [4] * 47,
            "COL_MONTAN": ["OUI"] * 47,
            "SOUS_SOL": ["NON"] * 47,
            "SOUS_SOL_C": ["NON"] * 47,
            "RACCORDEME": ["COLONNE MONTANTE"] * 47,
            "BPE_CODE": [bpe_value] * 47,
        },
        geometry=[Point(-8.53 + index / 100000, 33.22) for index in range(47)],
        crs=crs,
    )
    if extra_layer:
        layers[extra_layer] = gpd.GeoDataFrame(
            {"CODE": [f"SECRET-{extra_layer}"]},
            geometry=[Point(-8.53, 33.22)],
            crs=crs,
        )
    hidden = {layer: frame.iloc[0:0].copy() for layer, frame in layers.items()}
    return ProjectedSurveyScenario(
        scenario_id="eja02_minimal_v1",
        profile_id="eja02_building_access",
        random_seed=301,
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
    scenario=None,
    *,
    project_id="EJA02-MRJ02",
    mode=RuleExecutionMode.RESEARCH,
    source_roles=("SURVEY_INPUT",),
):
    return Eja02PlannerInput.from_scenario(
        scenario or _scenario(),
        project_id=project_id,
        execution_mode=mode,
        public_source_roles=source_roles,
    )


def _codes(result):
    return {item.code for item in result.findings}


def test_valid_eja02_input_audit_accepts_public_minimal_scene() -> None:
    result = audit_eja02_input(_input(), rule_digest=RULE_DIGEST, generated_at=NOW)

    assert result.stage_run.stage is AssistedDesignStage.INPUT_AUDIT
    assert result.stage_run.blocked_reason_codes == ()
    assert result.report.hard_failure_codes == ()
    assert result.report.metrics["site_count"] == 1
    assert result.report.metrics["imb_count"] == 47
    assert result.report.metrics["demand_total"] == 804


def test_audit_requires_eja02_scope_and_explicit_research_or_scenario_mode() -> None:
    wrong_project = audit_eja02_input(
        _input(project_id="HCA02"), rule_digest=RULE_DIGEST, generated_at=NOW
    )
    formal = audit_eja02_input(
        _input(mode=RuleExecutionMode.FORMAL), rule_digest=RULE_DIGEST, generated_at=NOW
    )

    assert "PROJECT_SCOPE_INVALID" in _codes(wrong_project)
    assert "EXECUTION_MODE_NOT_ALLOWED" in _codes(formal)
    assert wrong_project.stage_run.blocked_reason_codes
    assert formal.stage_run.blocked_reason_codes


def test_audit_blocks_answer_field_designed_layer_and_hidden_source_role() -> None:
    answer = audit_eja02_input(
        _input(_scenario(bpe_value="PBO-SECRET")), rule_digest=RULE_DIGEST, generated_at=NOW
    )
    designed = audit_eja02_input(
        _input(_scenario(extra_layer="BOITE")), rule_digest=RULE_DIGEST, generated_at=NOW
    )
    hidden = audit_eja02_input(
        _input(source_roles=("SURVEY_INPUT", "HIDDEN_TRUTH")),
        rule_digest=RULE_DIGEST,
        generated_at=NOW,
    )

    assert "ANSWER_FIELD_NOT_MASKED" in _codes(answer)
    assert "HIDDEN_TRUTH_LEAK_DETECTED" in _codes(designed)
    assert "HIDDEN_TRUTH_LEAK_DETECTED" in _codes(hidden)
    assert all(
        item.severity is StageFindingSeverity.ERROR
        for result in (answer, designed, hidden)
        for item in result.findings
        if item.code in {"ANSWER_FIELD_NOT_MASKED", "HIDDEN_TRUTH_LEAK_DETECTED"}
    )

    blocked_demand = normalize_eja02_demands(
        _input(_scenario(bpe_value="PBO-SECRET")),
        answer.stage_run,
        rule_digest=RULE_DIGEST,
        generated_at=NOW,
    )
    assert blocked_demand.demands == ()
    assert blocked_demand.stage_run.blocked_reason_codes == ("UPSTREAM_BLOCKED",)


def test_audit_requires_explicit_bpe_code_mask_declaration() -> None:
    result = audit_eja02_input(
        _input(_scenario(masked_fields=())),
        rule_digest=RULE_DIGEST,
        generated_at=NOW,
    )

    assert "ANSWER_FIELD_MASK_DECLARATION_MISSING" in _codes(result)
    assert result.stage_run.blocked_reason_codes


def test_audit_reports_root_geometry_code_demand_and_crs_failures() -> None:
    scenario = _scenario(crs=None)
    scenario.public_layers["SITE"].loc[1] = scenario.public_layers["SITE"].iloc[0]
    scenario.public_layers["IMB"].at[0, "CODE"] = None
    scenario.public_layers["IMB"].at[1, "geometry"] = None
    scenario.public_layers["IMB"].at[2, "NB_LOC_TOT"] = -1

    result = audit_eja02_input(_input(scenario), rule_digest=RULE_DIGEST, generated_at=NOW)

    assert {
        "ROOT_SITE_NOT_UNIQUE",
        "IMB_CODE_INVALID",
        "IMB_GEOMETRY_MISSING",
        "DEMAND_VALUE_INVALID",
        "CRS_UNKNOWN",
    } <= _codes(result)


def test_demand_normalization_preserves_47_records_and_804_demand_with_native_aliases() -> None:
    planner_input = _input()
    audit = audit_eja02_input(planner_input, rule_digest=RULE_DIGEST, generated_at=NOW)

    result = normalize_eja02_demands(
        planner_input,
        audit.stage_run,
        rule_digest=RULE_DIGEST,
        generated_at=NOW,
    )

    assert result.stage_run.stage is AssistedDesignStage.DEMAND_NORMALIZATION
    assert len(result.demands) == 47
    assert sum(item.residential_demand for item in result.demands) == 804
    assert sum(item.commercial_demand for item in result.demands) == 0
    assert sum(item.total_demand for item in result.demands) == 804
    assert {item.building_type for item in result.demands} == {"IMMEUBLE"}
    assert {item.floor_count for item in result.demands} == {4}
    assert {item.vertical_riser_state for item in result.demands} == {"OUI"}
    assert {item.surveyed_access_mode for item in result.demands} == {"COLONNE MONTANTE"}
    assert result.report.hard_failure_codes == ()


def test_unknown_demand_remains_unknown_and_unbalanced_demand_is_not_conserved() -> None:
    unknown_scenario = _scenario()
    unknown_scenario.public_layers["IMB"].at[0, "NB_LOC_PRO"] = None
    unknown = normalize_eja02_demands(
        _input(unknown_scenario),
        audit_eja02_input(_input(unknown_scenario), rule_digest=RULE_DIGEST, generated_at=NOW).stage_run,
        rule_digest=RULE_DIGEST,
        generated_at=NOW,
    )
    assert unknown.demands[0].commercial_demand is None
    assert "NB_LOC_PRO" in unknown.demands[0].unknown_fields
    assert "DEMAND_UNKNOWN" in _codes(unknown)

    unbalanced_scenario = _scenario()
    unbalanced_scenario.public_layers["IMB"].at[0, "NB_LOC_TOT"] = 999
    planner_input = _input(unbalanced_scenario)
    unbalanced = normalize_eja02_demands(
        planner_input,
        audit_eja02_input(planner_input, rule_digest=RULE_DIGEST, generated_at=NOW).stage_run,
        rule_digest=RULE_DIGEST,
        generated_at=NOW,
    )
    assert "DEMAND_NOT_CONSERVED" in _codes(unbalanced)
