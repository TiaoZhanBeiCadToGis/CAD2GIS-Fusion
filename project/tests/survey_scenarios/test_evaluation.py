from __future__ import annotations

import json
import shutil
from dataclasses import asdict
from pathlib import Path

import geopandas as gpd
import pyogrio
import pytest

from cad2gis.survey_scenarios import write_survey_scenario_package
from scripts.freeze_design_input import BUSINESS_LAYERS


@pytest.fixture
def package_root(tmp_path, projected, policy) -> Path:
    root = tmp_path / "scenario"
    write_survey_scenario_package(projected, policy, root)
    return root


@pytest.fixture
def truth_result_gpkg(tmp_path, package_root) -> Path:
    result = tmp_path / "truth-result.gpkg"
    shutil.copy2(package_root / "hidden_truth" / "full_design.gpkg", result)
    return result


def _read_truth_frames(package_root: Path) -> dict[str, gpd.GeoDataFrame]:
    source = package_root / "hidden_truth" / "full_design.gpkg"
    return {layer: gpd.read_file(source, layer=layer) for layer in BUSINESS_LAYERS}


def _write_result(path: Path, frames: dict[str, gpd.GeoDataFrame]) -> Path:
    for index, (layer, frame) in enumerate(frames.items()):
        kinds = sorted(set(frame.geometry.geom_type.dropna())) if not frame.empty else []
        pyogrio.write_dataframe(
            frame,
            path,
            layer=layer,
            driver="GPKG",
            append=index > 0,
            geometry_type=kinds[0] if len(kinds) == 1 else "Unknown",
        )
    return path


def test_full_truth_copy_scores_perfectly(package_root, truth_result_gpkg) -> None:
    from cad2gis.survey_scenarios import evaluate_completed_design

    report = evaluate_completed_design(truth_result_gpkg, package_root)

    assert report.hard_failures == []
    assert report.eligible is True
    assert report.metrics["demand_coverage"] == 1.0
    assert report.metrics["service_assignment_match"] == 1.0
    assert report.metrics["root_reachable_demand_ratio"] == 1.0
    assert report.metrics["root_reachable_boite_ratio"] == 1.0
    assert report.metrics["topology_edge_f1"] == 1.0
    assert report.metrics["topology_cycle_rank"] == 0.0
    assert report.metrics["mean_nearest_boite_distance_m"] == 0.0
    assert report.metrics["mean_nearest_ptech_distance_m"] == 0.0
    assert report.metrics["mean_nearest_cable_hausdorff_m"] == 0.0
    assert report.metrics["zpm_best_match_iou"] == 1.0
    assert report.metrics["znro_best_match_iou"] == 1.0
    assert report.metrics["cable_capacity_total_difference"] == 0.0
    assert report.metrics["demand_total_difference"] == 0.0
    assert all(item.code_f1 == 1.0 for item in report.layers.values())


def test_report_exposes_deterministic_metric_details_without_hidden_ids(
    package_root, truth_result_gpkg
) -> None:
    from cad2gis.survey_scenarios import evaluate_completed_design

    first = evaluate_completed_design(truth_result_gpkg, package_root)
    second = evaluate_completed_design(truth_result_gpkg, package_root)

    assert first.schema_version == "2.0"
    assert tuple(first.metric_details) == tuple(sorted(first.metric_details))
    assert first.metric_details["demand_coverage"].classification == "HARD_GATE"
    assert first.metric_details["service_assignment_match"].classification == "SOFT_TRUTH"
    assert first.metric_details["service_assignment_match"].basis == "HISTORICAL_IMB_BPE_CODE"
    assert first.unavailable_metrics == []
    assert asdict(first) == asdict(second)
    serialized = json.dumps(asdict(first), sort_keys=True, allow_nan=False)
    assert "PBO-" not in serialized
    assert "BPE-" not in serialized


def test_missing_business_layer_is_hard_failure(tmp_path, package_root) -> None:
    from cad2gis.survey_scenarios import evaluate_completed_design

    frames = _read_truth_frames(package_root)
    frames.pop("ZNRO")
    report = evaluate_completed_design(_write_result(tmp_path / "missing.gpkg", frames), package_root)
    assert "RESULT_LAYER_SET_INVALID" in report.hard_failures
    assert report.eligible is False


@pytest.mark.parametrize(
    ("case", "expected"),
    [
        ("duplicate", "RESULT_CODE_DUPLICATE"),
        ("demand", "DEMAND_BALANCE_FAILED"),
        ("bpe", "IMB_BOITE_REFERENCE_MISSING"),
        ("endpoint", "CABLE_ENDPOINT_REFERENCE_MISSING"),
        ("crs", "RESULT_CRS_MISMATCH"),
        ("capacity", "CABLE_CAPACITY_EXCEEDED"),
    ],
)
def test_hard_constraint_failures(tmp_path, package_root, case, expected) -> None:
    from cad2gis.survey_scenarios import evaluate_completed_design

    frames = _read_truth_frames(package_root)
    if case == "duplicate":
        frames["IMB"].loc[1, "CODE"] = frames["IMB"].loc[0, "CODE"]
    elif case == "demand":
        frames["IMB"].loc[0, "NB_LOC_TOT"] = 999
    elif case == "bpe":
        frames["IMB"].loc[0, "BPE_CODE"] = "MISSING-BOITE"
    elif case == "endpoint":
        frames["CABLE"].loc[0, ["ORIGINE", "EXTREMITE"]] = ["MISSING-A", "MISSING-B"]
    elif case == "crs":
        frames["IMB"] = frames["IMB"].to_crs("EPSG:3857")
    elif case == "capacity":
        frames["CABLE"].loc[0, "CAPACITE"] = 1
    result = _write_result(tmp_path / f"{case}.gpkg", frames)

    report = evaluate_completed_design(result, package_root)

    assert expected in report.hard_failures
    assert report.eligible is False


def test_multiple_valid_design_can_score_nonperfect_soft_codes(tmp_path, package_root) -> None:
    from cad2gis.survey_scenarios import evaluate_completed_design

    frames = _read_truth_frames(package_root)
    frames["BOITE"].loc[0, "CODE"] = "BPE-ALTERNATIVE"
    frames["BOITE"].loc[0, "geometry"] = frames["BOITE"].loc[0, "geometry"].buffer(0.01).centroid
    frames["IMB"].loc[:, "BPE_CODE"] = "BPE-ALTERNATIVE"
    frames["CABLE"].loc[0, "CODE"] = "CB-ALTERNATIVE"
    frames["CABLE"].loc[0, "EXTREMITE"] = "BPE-ALTERNATIVE"
    frames["CABLE"].loc[0, "geometry"] = frames["CABLE"].loc[0, "geometry"].parallel_offset(0.01)
    result = _write_result(tmp_path / "alternative.gpkg", frames)

    report = evaluate_completed_design(result, package_root)

    assert report.eligible is True
    assert report.metrics["demand_coverage"] == 1.0
    assert report.metrics["root_reachable_demand_ratio"] == 1.0
    assert report.metrics["topology_edge_f1"] < 1.0
    assert report.metrics["mean_nearest_boite_distance_m"] > 0.0
    assert report.metrics["mean_nearest_cable_hausdorff_m"] > 0.0
    assert report.layers["BOITE"].code_f1 < 1.0
    assert report.layers["CABLE"].code_f1 < 1.0


def test_served_demand_must_be_connected_to_a_site_root(tmp_path, package_root) -> None:
    from cad2gis.survey_scenarios import evaluate_completed_design

    frames = _read_truth_frames(package_root)
    frames["CABLE"] = frames["CABLE"].iloc[0:0].copy()

    report = evaluate_completed_design(
        _write_result(tmp_path / "disconnected.gpkg", frames), package_root
    )

    assert report.metrics["demand_coverage"] == 1.0
    assert report.metrics["root_reachable_demand_ratio"] == 0.0
    assert report.metrics["root_reachable_boite_ratio"] == 0.0
    assert "SERVED_DEMAND_NOT_ROOT_REACHABLE" in report.hard_failures
    assert report.eligible is False


def test_unavailable_spatial_metric_is_explicit_not_invented_zero(
    tmp_path, package_root
) -> None:
    from cad2gis.survey_scenarios import evaluate_completed_design

    frames = _read_truth_frames(package_root)
    frames["PTECH"] = frames["PTECH"].iloc[0:0].copy()

    report = evaluate_completed_design(
        _write_result(tmp_path / "missing-ptech.gpkg", frames), package_root
    )

    name = "mean_nearest_ptech_distance_m"
    assert name not in report.metrics
    assert report.metric_details[name].value is None
    assert report.metric_details[name].unavailable_reason == "RESULT_GEOMETRY_EMPTY"
    assert name in report.unavailable_metrics


def test_internally_balanced_but_changed_total_demand_is_rejected(
    tmp_path, package_root
) -> None:
    from cad2gis.survey_scenarios import evaluate_completed_design

    frames = _read_truth_frames(package_root)
    frames["IMB"].loc[0, "NB_LOC_RES"] += 1
    frames["IMB"].loc[0, "NB_LOC_TOT"] += 1

    report = evaluate_completed_design(
        _write_result(tmp_path / "changed-demand.gpkg", frames), package_root
    )

    assert report.metrics["demand_total_difference"] == 1.0
    assert "DEMAND_TOTAL_MISMATCH" in report.hard_failures
    assert report.eligible is False


def test_unknown_capacity_allocation_is_reported_without_inventing_failure(
    tmp_path, package_root
) -> None:
    from cad2gis.survey_scenarios import evaluate_completed_design

    frames = _read_truth_frames(package_root)
    frames["CABLE"].loc[0, "NB_FIBRE_U"] = None

    report = evaluate_completed_design(
        _write_result(tmp_path / "unknown-capacity.gpkg", frames), package_root
    )

    assert "CAPACITY_VALUE_INVALID" not in report.hard_failures
    assert "CABLE_CAPACITY_ALLOCATION_UNKNOWN" in report.warnings
    assert report.metrics["capacity_unknown_count"] == 1.0
    assert report.metrics["capacity_evaluable_ratio"] == 0.0
    assert report.eligible is True
