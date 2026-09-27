from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
import json

import geopandas as gpd
import pandas as pd
import pyogrio
import pytest
from shapely.geometry import LineString, Point, Polygon

from cad2gis.survey_scenarios import (
    CapacityRule,
    DemandRule,
    FactStatus,
    FieldAction,
    FieldRule,
    LayerAction,
    SurveyScenarioPolicy,
    project_source_pair,
)
from cad2gis.survey_scenarios.sources import load_source_pair
from scripts.freeze_design_input import BUSINESS_LAYERS


@dataclass(frozen=True)
class SourceDirectories:
    survey: Path
    full: Path


_GEOMETRY_TYPES = {
    "SITE": "Point",
    "BOITE": "Point",
    "PTECH": "Point",
    "IMB": "Point",
    "CABLE": "LineString",
    "INFRASTRUCTURE": "LineString",
    "ZPM": "Polygon",
    "ZNRO": "Polygon",
}


def _empty_frame(columns: dict[str, str], crs: str = "EPSG:4326") -> gpd.GeoDataFrame:
    data = {name: pd.Series(dtype=dtype) for name, dtype in columns.items()}
    return gpd.GeoDataFrame(data, geometry=gpd.GeoSeries([], crs=crs), crs=crs)


def _write_layer(directory: Path, layer: str, rows: list[dict[str, object]], columns: dict[str, str]) -> None:
    path = directory / f"{layer}.shp"
    if rows:
        frame = gpd.GeoDataFrame(rows, geometry="geometry", crs="EPSG:4326")
    else:
        frame = _empty_frame(columns)
    pyogrio.write_dataframe(
        frame,
        path,
        driver="ESRI Shapefile",
        geometry_type=_GEOMETRY_TYPES[layer],
        encoding="UTF-8",
    )


def write_source_bundles(root: Path) -> SourceDirectories:
    survey = root / "survey"
    full = root / "full"
    survey.mkdir(parents=True)
    full.mkdir(parents=True)

    schemas = {
        "SITE": {"CODE": "object", "ROLE": "object"},
        "BOITE": {"CODE": "object", "PTECH_CODE": "object"},
        "PTECH": {"CODE": "object", "TYPE": "object"},
        "IMB": {
            "CODE": "object",
            "BPE_CODE": "object",
            "NB_LOC_RES": "int64",
            "NB_LOC_PRO": "int64",
            "NB_LOC_TOT": "int64",
        },
        "CABLE": {
            "CODE": "object",
            "ORIGINE": "object",
            "EXTREMITE": "object",
            "CAPACITE": "int64",
            "NB_FIBRE_U": "int64",
            "NB_FIBRE_D": "int64",
        },
        "INFRASTRUCTURE": {"CODE": "object", "TYPE": "object"},
        "ZPM": {"CODE": "object"},
        "ZNRO": {"CODE": "object"},
    }
    survey_rows = {
        "SITE": [{"CODE": "NRO-1", "ROLE": "NRO", "geometry": Point(0, 0)}],
        "IMB": [
            {
                "CODE": "IMB-1",
                "BPE_CODE": "BPE-1",
                "NB_LOC_RES": 1,
                "NB_LOC_PRO": 1,
                "NB_LOC_TOT": 2,
                "geometry": Point(1, 0),
            },
            {
                "CODE": "IMB-2",
                "BPE_CODE": "BPE-1",
                "NB_LOC_RES": 2,
                "NB_LOC_PRO": 0,
                "NB_LOC_TOT": 2,
                "geometry": Point(2, 0),
            },
        ],
    }
    full_rows = {
        "SITE": [
            {"CODE": "NRO-1", "ROLE": "NRO", "geometry": Point(0, 0)},
            {"CODE": "PM-1", "ROLE": "PM", "geometry": Point(0.5, 0)},
        ],
        "BOITE": [{"CODE": "BPE-1", "PTECH_CODE": "PT-1", "geometry": Point(1.5, 0)}],
        "PTECH": [{"CODE": "PT-1", "TYPE": "CHAMBRE", "geometry": Point(1.5, 0)}],
        "IMB": survey_rows["IMB"],
        "CABLE": [
            {
                "CODE": "CB-1",
                "ORIGINE": "NRO-1",
                "EXTREMITE": "BPE-1",
                "CAPACITE": 24,
                "NB_FIBRE_U": 12,
                "NB_FIBRE_D": 2,
                "geometry": LineString([(0, 0), (1.5, 0)]),
            }
        ],
        "INFRASTRUCTURE": [
            {"CODE": "INF-1", "TYPE": "DUCT", "geometry": LineString([(0, 0), (2, 0)])}
        ],
        "ZPM": [
            {"CODE": "ZPM-1", "geometry": Polygon([(0, -1), (3, -1), (3, 1), (0, -1)])}
        ],
        "ZNRO": [
            {"CODE": "ZNRO-1", "geometry": Polygon([(-1, -2), (4, -2), (4, 2), (-1, -2)])}
        ],
    }
    for layer in BUSINESS_LAYERS:
        _write_layer(survey, layer, survey_rows.get(layer, []), schemas[layer])
        _write_layer(full, layer, full_rows.get(layer, []), schemas[layer])
    return SourceDirectories(survey=survey, full=full)


@pytest.fixture
def source_pair(tmp_path: Path) -> SourceDirectories:
    return write_source_bundles(tmp_path)


@pytest.fixture
def policy() -> SurveyScenarioPolicy:
    survey_counts = {layer: 0 for layer in BUSINESS_LAYERS}
    survey_counts.update(SITE=1, IMB=2)
    full_counts = {layer: 1 for layer in BUSINESS_LAYERS}
    full_counts.update(SITE=2, IMB=2)
    actions = {layer: LayerAction.EMPTY_SURVEY_SCHEMA for layer in BUSINESS_LAYERS}
    actions.update(SITE=LayerAction.COPY_SURVEY, IMB=LayerAction.COPY_SURVEY)
    return SurveyScenarioPolicy(
        schema_version="1.0",
        policy_version="1.0.0",
        scenario_id="fixture",
        profile_id="fixture-profile",
        business_layers=BUSINESS_LAYERS,
        random_seed=0,
        expected_survey_counts=MappingProxyType(survey_counts),
        expected_full_counts=MappingProxyType(full_counts),
        layer_actions=MappingProxyType(actions),
        field_rules=MappingProxyType(
            {
                "IMB.BPE_CODE": FieldRule(
                    action=FieldAction.MASK_NULL,
                    status=FactStatus.UNRESOLVED,
                    reason="design-result leakage",
                )
            }
        ),
        demand_rule=DemandRule("NB_LOC_RES", "NB_LOC_PRO", "NB_LOC_TOT", 3, 1, 4),
        capacity_rules=(CapacityRule("CABLE", "CAPACITE", ("NB_FIBRE_U", "NB_FIBRE_D")),),
    )


@pytest.fixture
def projected(source_pair: SourceDirectories, policy: SurveyScenarioPolicy):
    return project_source_pair(load_source_pair(source_pair.survey, source_pair.full, policy), policy)


def policy_payload(policy: SurveyScenarioPolicy) -> dict[str, object]:
    return {
        "schema_version": policy.schema_version,
        "policy_version": policy.policy_version,
        "scenario_id": policy.scenario_id,
        "profile_id": policy.profile_id,
        "business_layers": list(policy.business_layers),
        "random_seed": policy.random_seed,
        "expected_survey_counts": dict(policy.expected_survey_counts),
        "expected_full_counts": dict(policy.expected_full_counts),
        "layer_actions": {key: value.value for key, value in policy.layer_actions.items()},
        "field_rules": {
            key: {"action": value.action.value, "status": value.status.value, "reason": value.reason}
            for key, value in policy.field_rules.items()
        },
        "demand_rule": {
            "residential_field": policy.demand_rule.residential_field,
            "business_field": policy.demand_rule.business_field,
            "total_field": policy.demand_rule.total_field,
            "expected_residential": policy.demand_rule.expected_residential,
            "expected_business": policy.demand_rule.expected_business,
            "expected_total": policy.demand_rule.expected_total,
        },
        "capacity_rules": [
            {
                "layer": rule.layer,
                "capacity_field": rule.capacity_field,
                "allocation_fields": list(rule.allocation_fields),
            }
            for rule in policy.capacity_rules
        ],
    }


@pytest.fixture
def policy_path(tmp_path: Path, policy: SurveyScenarioPolicy) -> Path:
    path = tmp_path / "policy.yaml"
    path.write_text(json.dumps(policy_payload(policy), ensure_ascii=False), encoding="utf-8")
    return path


@pytest.fixture
def policy_payload_data(policy: SurveyScenarioPolicy) -> dict[str, object]:
    return policy_payload(policy)
