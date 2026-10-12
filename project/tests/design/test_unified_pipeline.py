from __future__ import annotations

import json
from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timezone
from pathlib import Path
from types import MappingProxyType

import geopandas as gpd
import pandas as pd
import pytest

from cad2gis.design import (
    AssistedDesignStage,
    StageContractError,
    StageRun,
    UnifiedAssistedDesignResult,
    UnifiedCapabilityStatus,
    UnifiedDesignRequest,
    UnifiedDetailLevel,
    UnifiedStageSummary,
    run_eja02_assisted_design,
    run_hca02_assisted_design,
    run_hca03_assisted_design,
    run_unified_assisted_design,
    supported_design_projects,
    unified_pipeline,
)
from cad2gis.survey_scenarios import (
    ProjectedSurveyScenario,
    load_survey_synthesis_policy,
    synthesize_survey_scenario,
)
from scripts.freeze_design_input import BUSINESS_LAYERS
from tests.design.test_eja02_input_audit import _scenario as eja02_input_scenario
from tests.design.test_hca03_corridor import _carrier_layers
from tests.design.test_pbo_planning import CONFIG
from tests.design.test_pbo_planning import _scenario as eja02_scenario
from tests.survey_scenarios.test_hca02_scenarios import _hca02_like_source
from tests.survey_scenarios.test_hca03_scenarios import _hca03_like_source

NOW = datetime(2026, 10, 11, 12, 0, tzinfo=timezone.utc)


def _scenario() -> ProjectedSurveyScenario:
    layers = {
        layer: gpd.GeoDataFrame(
            {"CODE": pd.Series(dtype="object")},
            geometry=gpd.GeoSeries([], crs="EPSG:4326"),
            crs="EPSG:4326",
        )
        for layer in BUSINESS_LAYERS
    }
    hidden = {layer: frame.copy(deep=True) for layer, frame in layers.items()}
    return ProjectedSurveyScenario(
        scenario_id="contract_fixture_v1",
        profile_id="contract_fixture",
        random_seed=1,
        public_layers=MappingProxyType(layers),
        hidden_layers=MappingProxyType(hidden),
        evidence=(),
        correspondences=(),
        masked_fields=("IMB.BPE_CODE",),
        source_fingerprints=MappingProxyType({"fixture": "F" * 64}),
        semantic_digest="E" * 64,
        transformations=(),
    )


def test_supported_project_registry_is_explicit_and_stable() -> None:
    assert supported_design_projects() == ("EJA02-MRJ02", "HCA02", "HCA03")


def test_request_parses_detail_level_and_requires_timezone() -> None:
    request = UnifiedDesignRequest(
        project_id="HCA03",
        scenario=_scenario(),
        config_root=Path("config"),
        generated_at=NOW,
        detail_level="BASE",
    )

    assert request.detail_level is UnifiedDetailLevel.BASE
    with pytest.raises(FrozenInstanceError):
        request.project_id = "HCA02"  # type: ignore[misc]

    with pytest.raises(StageContractError, match="STAGE_TIMEZONE_REQUIRED"):
        UnifiedDesignRequest(
            project_id="HCA03",
            scenario=_scenario(),
            config_root=Path("config"),
            generated_at=datetime(2026, 10, 11, 12, 0),  # noqa: DTZ001 - invalid fixture
        )


def test_request_rejects_unknown_project_and_detail_level() -> None:
    with pytest.raises(StageContractError, match="UNIFIED_PROJECT_UNSUPPORTED"):
        UnifiedDesignRequest(
            project_id="UNKNOWN",
            scenario=_scenario(),
            config_root=Path("config"),
            generated_at=NOW,
        )
    with pytest.raises(StageContractError, match="UNIFIED_DETAIL_LEVEL_INVALID"):
        UnifiedDesignRequest(
            project_id="HCA03",
            scenario=_scenario(),
            config_root=Path("config"),
            generated_at=NOW,
            detail_level="MAGIC",
        )


def test_result_record_is_json_safe_and_excludes_native_result() -> None:
    request = UnifiedDesignRequest(
        project_id="HCA03",
        scenario=_scenario(),
        config_root=Path("config"),
        generated_at=NOW,
    )
    stage = UnifiedStageSummary(
        stage="INPUT_AUDIT",
        status=UnifiedCapabilityStatus.COMPLETE,
        run_count=1,
        candidate_count=0,
        blocked_reason_codes=(),
        business_digests=("A" * 64,),
    )
    result = UnifiedAssistedDesignResult(
        request=request,
        adapter_id="HCA03_ADAPTER_V1",
        public_digest="B" * 64,
        stage_summaries=(stage,),
        capability_status=MappingProxyType(
            {"INPUT_AUDIT": UnifiedCapabilityStatus.COMPLETE}
        ),
        option_count=2,
        blocked_reason_codes=(),
        construction_grade=False,
        native_result=object(),
    )

    record = result.to_record()

    assert "native_result" not in record
    assert record["capability_status"] == {"INPUT_AUDIT": "COMPLETE"}
    assert record["stage_summaries"][0]["stage"] == "INPUT_AUDIT"
    assert json.loads(json.dumps(record, allow_nan=False))["option_count"] == 2


def test_stage_summary_normalizes_public_status_values() -> None:
    summary = UnifiedStageSummary(
        stage="input_audit",
        status="COMPLETE",  # type: ignore[arg-type]
        run_count=1,
        candidate_count=0,
        blocked_reason_codes=(),
        business_digests=("A" * 64,),
    )

    assert summary.status is UnifiedCapabilityStatus.COMPLETE
    assert summary.to_record()["status"] == "COMPLETE"

    with pytest.raises(StageContractError, match="STAGE_ENUM_INVALID"):
        UnifiedStageSummary(
            stage="INPUT_AUDIT",
            status="UNKNOWN",  # type: ignore[arg-type]
            run_count=1,
            candidate_count=0,
            blocked_reason_codes=(),
            business_digests=("A" * 64,),
        )


def _hca02_scenario() -> ProjectedSurveyScenario:
    policy = load_survey_synthesis_policy(CONFIG / "survey_scenarios" / "hca02_reuse.yaml")
    return synthesize_survey_scenario(_hca02_like_source(), policy)


def _hca03_scenario() -> ProjectedSurveyScenario:
    policy = load_survey_synthesis_policy(CONFIG / "survey_scenarios" / "hca03_reuse.yaml")
    return synthesize_survey_scenario(_hca03_like_source(), policy)


@pytest.mark.parametrize(
    ("project_id", "scenario", "mvp_name", "native_runner"),
    [
        ("EJA02-MRJ02", eja02_scenario, "eja02_mvp.yaml", run_eja02_assisted_design),
        ("HCA02", _hca02_scenario, "hca02_mvp.yaml", run_hca02_assisted_design),
        ("HCA03", _hca03_scenario, "hca03_mvp.yaml", run_hca03_assisted_design),
    ],
)
def test_unified_base_adapters_preserve_native_digest_and_option_count(
    project_id, scenario, mvp_name, native_runner
) -> None:
    public = scenario()
    native = native_runner(
        public,
        config_root=CONFIG,
        mvp_config_path=CONFIG / "design" / mvp_name,
        generated_at=NOW,
    )

    unified = run_unified_assisted_design(
        UnifiedDesignRequest(project_id, public, CONFIG, NOW)
    )

    planner_input = getattr(native, "planner_input", None) or native.base.planner_input
    assert unified.public_digest == planner_input.public_digest
    assert unified.option_count == len(native.options)
    assert type(unified.native_result) is type(native)
    unified_input = (
        getattr(unified.native_result, "planner_input", None)
        or unified.native_result.base.planner_input
    )
    assert unified_input.public_digest == planner_input.public_digest
    assert unified.construction_grade is False
    assert unified.capability_status[AssistedDesignStage.INPUT_AUDIT.value] in {
        UnifiedCapabilityStatus.COMPLETE,
        UnifiedCapabilityStatus.BLOCKED,
    }


def test_only_hca03_accepts_detailed_mode_and_reaches_detailed_stages() -> None:
    for project_id, scenario in (
        ("EJA02-MRJ02", eja02_scenario()),
        ("HCA02", _hca02_scenario()),
    ):
        with pytest.raises(
            StageContractError, match="UNIFIED_DETAIL_LEVEL_UNSUPPORTED"
        ):
            run_unified_assisted_design(
                UnifiedDesignRequest(
                    project_id,
                    scenario,
                    CONFIG,
                    NOW,
                    detail_level=UnifiedDetailLevel.DETAILED,
                )
            )

    result = run_unified_assisted_design(
        UnifiedDesignRequest(
            "HCA03",
            _carrier_layers(),
            CONFIG,
            NOW,
            detail_level=UnifiedDetailLevel.DETAILED,
        )
    )

    assert result.option_count == 4
    assert result.capability_status[AssistedDesignStage.FIBRE_DRAFT.value] is (
        UnifiedCapabilityStatus.COMPLETE
    )
    assert result.capability_status[AssistedDesignStage.FINAL_REVIEW.value] is (
        UnifiedCapabilityStatus.COMPLETE
    )
    assert result.to_record()["construction_grade"] is False


@pytest.mark.parametrize(
    ("scenario", "expected_code"),
    [
        (eja02_input_scenario(masked_fields=()), "ANSWER_FIELD_MASK_DECLARATION_MISSING"),
        (eja02_input_scenario(bpe_value="PBO-SECRET"), "ANSWER_FIELD_NOT_MASKED"),
        (eja02_input_scenario(extra_layer="BOITE"), "HIDDEN_TRUTH_LEAK_DETECTED"),
    ],
)
def test_unified_summary_preserves_hidden_truth_blockers(scenario, expected_code) -> None:
    result = run_unified_assisted_design(
        UnifiedDesignRequest("EJA02-MRJ02", scenario, CONFIG, NOW)
    )

    assert result.option_count == 0
    assert expected_code in result.blocked_reason_codes
    assert result.capability_status[AssistedDesignStage.INPUT_AUDIT.value] is (
        UnifiedCapabilityStatus.BLOCKED
    )
    serialized = json.dumps(result.to_record(), allow_nan=False)
    assert "PBO-SECRET" not in serialized
    assert "native_result" not in serialized


def test_unified_runner_rejects_mixed_stage_input_digests(monkeypatch) -> None:
    scenario = eja02_scenario()
    native = run_eja02_assisted_design(
        scenario,
        config_root=CONFIG,
        mvp_config_path=CONFIG / "design" / "eja02_mvp.yaml",
        generated_at=NOW,
    )
    original = native.common_stage_runs[0]
    bad_run = StageRun.create(
        scenario_id=original.scenario_id,
        stage=original.stage,
        input_digest="D" * 64,
        rule_digest=original.rule_digest,
        execution_context=original.execution_context,
        upstream_decision_digest=original.upstream_decision_digest,
        candidate_ids=original.candidate_ids,
        review_report_digest=original.review_report_digest,
        blocked_reason_codes=original.blocked_reason_codes,
        generated_at=original.generated_at,
    )
    mixed = replace(
        native,
        common_stage_runs=(bad_run, *native.common_stage_runs[1:]),
    )
    monkeypatch.setattr(unified_pipeline, "_run_native", lambda *_: mixed)

    with pytest.raises(StageContractError, match="UNIFIED_STAGE_INPUT_MISMATCH"):
        run_unified_assisted_design(
            UnifiedDesignRequest("EJA02-MRJ02", scenario, CONFIG, NOW)
        )


def test_unified_summary_is_deterministic_and_option_order_independent(monkeypatch) -> None:
    scenario = eja02_scenario()
    request = UnifiedDesignRequest("EJA02-MRJ02", scenario, CONFIG, NOW)
    left = run_unified_assisted_design(request)
    reversed_native = replace(
        left.native_result,
        options=tuple(reversed(left.native_result.options)),
    )
    monkeypatch.setattr(unified_pipeline, "_run_native", lambda *_: reversed_native)

    right = run_unified_assisted_design(request)

    assert left.to_record() == right.to_record()


def test_unified_runner_does_not_mutate_public_scenario_layers() -> None:
    scenario = _hca02_scenario()
    snapshots = {
        name: frame.copy(deep=True) for name, frame in scenario.public_layers.items()
    }

    run_unified_assisted_design(UnifiedDesignRequest("HCA02", scenario, CONFIG, NOW))

    assert all(
        scenario.public_layers[name].equals(before)
        for name, before in snapshots.items()
    )
