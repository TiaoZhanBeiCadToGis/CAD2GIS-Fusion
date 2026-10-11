from __future__ import annotations

import json
from dataclasses import FrozenInstanceError
from datetime import datetime, timezone
from pathlib import Path
from types import MappingProxyType

import geopandas as gpd
import pandas as pd
import pytest

from cad2gis.design import (
    StageContractError,
    UnifiedAssistedDesignResult,
    UnifiedCapabilityStatus,
    UnifiedDesignRequest,
    UnifiedDetailLevel,
    UnifiedStageSummary,
    supported_design_projects,
)
from cad2gis.survey_scenarios import ProjectedSurveyScenario
from scripts.freeze_design_input import BUSINESS_LAYERS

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
