from __future__ import annotations

from datetime import datetime, timezone

import geopandas as gpd
import pandas as pd
import pytest
from shapely.geometry import LineString, MultiLineString, Point, Polygon

from cad2gis.design import (
    Hca03AnomalyClass,
    Hca03ReviewInput,
    RuleExecutionMode,
    StageContractError,
    review_hca03_existing_design,
)
from scripts.freeze_design_input import BUSINESS_LAYERS

NOW = datetime(2026, 10, 10, 12, 0, tzinfo=timezone.utc)


def _empty(crs: str = "EPSG:4326") -> gpd.GeoDataFrame:
    return gpd.GeoDataFrame(
        {"CODE": pd.Series(dtype="object")},
        geometry=gpd.GeoSeries([], crs=crs),
        crs=crs,
    )


def _layers(*, second_bpe: bool = False, proximity_only: bool = False):
    site_point = Point(-7.5808, 33.2700)
    bpe_point = Point(-7.5805, 33.2705)
    pbo_point = Point(-7.5800, 33.2710)
    site = gpd.GeoDataFrame(
        {"CODE": ["BRD02-HCA03"], "TYPE": ["PM"], "X": [site_point.x], "Y": [site_point.y]},
        geometry=[site_point],
        crs="EPSG:4326",
    )
    imb = gpd.GeoDataFrame(
        {
            "CODE": ["IMB-001", "IMB-002", "IMB-003"],
            "BPE_CODE": ["PBO-001", "NR", "PBO-MISSING"],
            "X": [pbo_point.x, -7.5799, -7.5798],
            "Y": [pbo_point.y, 33.2711, 33.2712],
        },
        geometry=[pbo_point, Point(-7.5799, 33.2711), Point(-7.5798, 33.2712)],
        crs="EPSG:4326",
    )
    boite_rows = [
        {
            "CODE": "BPE-01",
            "TYPE": "BPE",
            "MODE_POSE": "CHAMBRE",
            "CODE_PTC": "PT-001",
            "CABLE_AMON": "CB-ROOT",
            "geometry": bpe_point,
        },
        {
            "CODE": "PBO-001",
            "TYPE": "PBO",
            "MODE_POSE": "IMMEUBLE",
            "CODE_PTC": "IMB-001",
            "CABLE_AMON": "CB-001X",
            "geometry": pbo_point,
        },
    ]
    if second_bpe:
        boite_rows.append(
            {
                "CODE": "BPE-02",
                "TYPE": "BPE",
                "MODE_POSE": "CHAMBRE",
                "CODE_PTC": "PT-001",
                "CABLE_AMON": "CB-ROOT",
                "geometry": bpe_point,
            }
        )
    boite = gpd.GeoDataFrame(boite_rows, geometry="geometry", crs="EPSG:4326")
    ptech = gpd.GeoDataFrame(
        {
            "CODE": ["PT-001", "PT-002", "PT-003"],
            "TYPE": ["CHAMBRE"] * 3,
            "X": [-7.5805, -7.58002, -7.58020],
            "Y": [33.2705, 33.2700, 33.2700],
        },
        geometry=[bpe_point, Point(-7.5800, 33.2700), Point(-7.5800, 33.2700)],
        crs="EPSG:4326",
    )
    bad_origin = "TOTALLY-WRONG" if proximity_only else "BPE-0"
    cable = gpd.GeoDataFrame(
        {
            "CODE": ["CB-ROOT", "CB-001", "CB-002"],
            "ORIGINE": ["BRD02-HCA03", "BPE-01", bad_origin],
            "EXTREMITE": ["BPE-01", "PBO-001", "PBO-001"],
            "CODE_INFRA": ["INF-ROOT", "INF-001", "INF-001"],
        },
        geometry=[
            LineString([site_point, bpe_point]),
            LineString([bpe_point, pbo_point]),
            LineString([bpe_point, pbo_point]),
        ],
        crs="EPSG:4326",
    )
    infra = gpd.GeoDataFrame(
        {
            "CODE": ["INF-ROOT", "INF-001"],
            "ORIGINE": ["BRD02-HCA03", "PT-001"],
            "EXTREMITE": ["PT-001", "IMB-001"],
        },
        geometry=[
            LineString([site_point, bpe_point]),
            LineString([bpe_point, pbo_point]),
        ],
        crs="EPSG:4326",
    )
    polygon = Polygon([(-7.582, 33.269), (-7.578, 33.269), (-7.578, 33.273), (-7.582, 33.269)])
    layers = {layer: _empty() for layer in BUSINESS_LAYERS}
    layers.update(
        SITE=site,
        IMB=imb,
        BOITE=boite,
        PTECH=ptech,
        CABLE=cable,
        INFRASTRUCTURE=infra,
        ZPM=gpd.GeoDataFrame({"CODE": ["ZPM-1"]}, geometry=[polygon], crs="EPSG:4326"),
        ZNRO=gpd.GeoDataFrame({"CODE": ["ZNRO-1"]}, geometry=[polygon], crs="EPSG:4326"),
    )
    return layers


def _review(layers=None):
    review_input = Hca03ReviewInput.from_layers(
        layers or _layers(),
        project_id="HCA03",
        execution_mode=RuleExecutionMode.SCENARIO,
        source_role="EXISTING_DESIGN_REVIEW",
    )
    return review_input, review_hca03_existing_design(review_input, generated_at=NOW)


def _candidate(result, layer: str, code: str, field: str):
    return next(
        item
        for item in result.repair_candidates
        if (item.layer, item.object_code, item.field) == (layer, code, field)
    )


def test_review_requires_explicit_existing_design_role_and_scenario_scope() -> None:
    with pytest.raises(StageContractError, match="HCA03_REVIEW_ROLE_INVALID"):
        Hca03ReviewInput.from_layers(
            _layers(),
            project_id="HCA03",
            execution_mode=RuleExecutionMode.SCENARIO,
            source_role="SURVEY_INPUT",
        )
    with pytest.raises(StageContractError, match="HCA03_REVIEW_MODE_INVALID"):
        Hca03ReviewInput.from_layers(
            _layers(),
            project_id="HCA03",
            execution_mode=RuleExecutionMode.FORMAL,
            source_role="EXISTING_DESIGN_REVIEW",
        )


def test_review_accepts_complete_layer_mapping_independent_of_mapping_order() -> None:
    layers = _layers()
    reversed_layers = dict(reversed(tuple(layers.items())))

    review_input = Hca03ReviewInput.from_layers(
        reversed_layers,
        project_id="HCA03",
        execution_mode=RuleExecutionMode.SCENARIO,
        source_role="EXISTING_DESIGN_REVIEW",
    )

    assert tuple(review_input.layers) == BUSINESS_LAYERS


def test_review_rejects_nonempty_geometry_layers_without_a_declared_crs() -> None:
    layers = _layers()
    layers["CABLE"] = layers["CABLE"].set_crs(None, allow_override=True)

    review_input = Hca03ReviewInput.from_layers(
        layers,
        project_id="HCA03",
        execution_mode=RuleExecutionMode.SCENARIO,
        source_role="EXISTING_DESIGN_REVIEW",
    )

    with pytest.raises(StageContractError, match="HCA03_REVIEW_CRS_MISSING"):
        review_hca03_existing_design(review_input, generated_at=NOW)


def test_review_classifies_nr_missing_reference_and_unique_supported_repairs() -> None:
    _, result = _review()

    nr = _candidate(result, "IMB", "IMB-002", "BPE_CODE")
    missing = _candidate(result, "IMB", "IMB-003", "BPE_CODE")
    upstream = _candidate(result, "BOITE", "PBO-001", "CABLE_AMON")
    origin = _candidate(result, "CABLE", "CB-002", "ORIGINE")

    assert nr.anomaly_class is Hca03AnomalyClass.UNASSIGNED_MARKER
    assert nr.proposed_value is None
    assert missing.anomaly_class is Hca03AnomalyClass.UNRESOLVED
    assert missing.proposed_value is None
    assert upstream.anomaly_class is Hca03AnomalyClass.UNIQUE_SUPPORTED
    assert upstream.proposed_value == "CB-001"
    assert origin.anomaly_class is Hca03AnomalyClass.UNIQUE_SUPPORTED
    assert origin.proposed_value == "BPE-01"
    assert all(item.manual_approval_required for item in result.repair_candidates)
    assert result.metrics["source_mutation_count"] == 0


def test_string_or_geometry_evidence_alone_never_selects_a_repair() -> None:
    _, proximity = _review(_layers(proximity_only=True))
    proximity_candidate = _candidate(proximity, "CABLE", "CB-002", "ORIGINE")

    layers = _layers()
    layers["CABLE"].loc[layers["CABLE"]["CODE"].eq("CB-002"), "geometry"] = [
        LineString([Point(-7.5790, 33.2720), Point(-7.5800, 33.2710)])
    ]
    _, string_only = _review(layers)
    string_candidate = _candidate(string_only, "CABLE", "CB-002", "ORIGINE")

    assert proximity_candidate.anomaly_class is Hca03AnomalyClass.UNRESOLVED
    assert proximity_candidate.proposed_value is None
    assert string_candidate.anomaly_class is Hca03AnomalyClass.UNRESOLVED
    assert string_candidate.proposed_value is None


def test_equal_supported_candidates_remain_multiple_and_unselected() -> None:
    _, result = _review(_layers(second_bpe=True))
    candidate = _candidate(result, "CABLE", "CB-002", "ORIGINE")

    assert candidate.anomaly_class is Hca03AnomalyClass.MULTIPLE_CANDIDATES
    assert candidate.proposed_value is None
    assert candidate.candidate_values == ("BPE-01", "BPE-02")


def test_duplicate_target_codes_never_collapse_into_a_unique_repair() -> None:
    layers = _layers()
    duplicate = layers["BOITE"].loc[layers["BOITE"]["CODE"].eq("BPE-01")].copy(deep=True)
    duplicate["geometry"] = [Point(-7.57, 33.28)]
    layers["BOITE"] = pd.concat([layers["BOITE"], duplicate], ignore_index=True)

    _, result = _review(layers)
    candidate = _candidate(result, "CABLE", "CB-002", "ORIGINE")

    assert candidate.anomaly_class is Hca03AnomalyClass.MULTIPLE_CANDIDATES
    assert candidate.proposed_value is None
    assert candidate.candidate_values == ("BPE-01",)


def test_bpe_mount_repair_never_selects_an_imb_even_when_code_and_geometry_match() -> None:
    layers = _layers()
    bpe_point = layers["BOITE"].loc[layers["BOITE"]["CODE"].eq("BPE-01")].geometry.iloc[0]
    layers["BOITE"].loc[layers["BOITE"]["CODE"].eq("BPE-01"), "CODE_PTC"] = "IMB-00X"
    layers["IMB"].loc[layers["IMB"]["CODE"].eq("IMB-001"), "geometry"] = [bpe_point]

    _, result = _review(layers)
    candidate = _candidate(result, "BOITE", "BPE-01", "CODE_PTC")

    assert candidate.anomaly_class is Hca03AnomalyClass.UNRESOLVED
    assert candidate.proposed_value is None


def test_cable_midspan_proximity_never_supports_a_boite_upstream_repair() -> None:
    layers = _layers()
    bpe_point = layers["BOITE"].loc[layers["BOITE"]["CODE"].eq("BPE-01")].geometry.iloc[0]
    pbo_point = layers["BOITE"].loc[layers["BOITE"]["CODE"].eq("PBO-001")].geometry.iloc[0]
    layers["CABLE"].loc[layers["CABLE"]["CODE"].eq("CB-001"), "geometry"] = [
        LineString([bpe_point, pbo_point, Point(-7.5795, 33.2715)])
    ]

    _, result = _review(layers)
    candidate = _candidate(result, "BOITE", "PBO-001", "CABLE_AMON")

    assert candidate.anomaly_class is Hca03AnomalyClass.UNRESOLVED
    assert candidate.proposed_value is None


def test_multipart_line_endpoint_order_is_not_invented_for_repairs() -> None:
    layers = _layers()
    bpe_point = layers["BOITE"].loc[layers["BOITE"]["CODE"].eq("BPE-01")].geometry.iloc[0]
    pbo_point = layers["BOITE"].loc[layers["BOITE"]["CODE"].eq("PBO-001")].geometry.iloc[0]
    midpoint = Point(-7.58025, 33.27075)
    layers["CABLE"].loc[layers["CABLE"]["CODE"].eq("CB-002"), "geometry"] = [
        MultiLineString(
            [
                LineString([bpe_point, midpoint]),
                LineString([midpoint, pbo_point]),
            ]
        )
    ]

    _, result = _review(layers)
    candidate = _candidate(result, "CABLE", "CB-002", "ORIGINE")

    assert candidate.anomaly_class is Hca03AnomalyClass.UNRESOLVED
    assert candidate.proposed_value is None
    assert candidate.evidence == ("NO_UNIQUE_INDEPENDENT_EVIDENCE",)


def test_coordinate_conflicts_use_thresholds_without_choosing_an_authority() -> None:
    _, result = _review()
    conflicts = {item.object_code: item for item in result.coordinate_conflicts}

    assert "PT-001" not in conflicts
    assert conflicts["PT-002"].priority == "WARNING"
    assert 1.0 < conflicts["PT-002"].distance_m < 10.0
    assert conflicts["PT-003"].priority == "HIGH"
    assert conflicts["PT-003"].distance_m > 10.0
    assert all(item.authoritative_source is None for item in conflicts.values())


def test_review_is_row_order_stable_and_does_not_mutate_caller_frames() -> None:
    layers = _layers()
    before = {name: frame.copy(deep=True) for name, frame in layers.items()}
    _, left = _review(layers)
    shuffled = {
        name: frame.sample(frac=1.0, random_state=9) if len(frame) else frame.copy(deep=True)
        for name, frame in layers.items()
    }
    _, right = _review(shuffled)

    assert left.result_digest == right.result_digest
    assert [item.candidate_id for item in left.repair_candidates] == [
        item.candidate_id for item in right.repair_candidates
    ]
    for name, frame in before.items():
        assert layers[name].equals(frame)
