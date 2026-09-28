from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import shutil
from types import MappingProxyType

import geopandas as gpd
import pytest

from cad2gis.survey_scenarios import ScenarioError
from scripts.freeze_design_input import BUSINESS_LAYERS


def test_inventory_reports_counts_fields_crs_and_shared_codes(source_pair, policy) -> None:
    from cad2gis.survey_scenarios.sources import inventory_source_pair, load_source_pair

    pair = load_source_pair(source_pair.survey, source_pair.full, policy)
    inventory = inventory_source_pair(pair)

    assert inventory.survey_counts["SITE"] == 1
    assert inventory.survey_counts["IMB"] == 2
    assert inventory.full_counts["SITE"] == 2
    assert inventory.shared_codes["IMB"] == 2
    assert inventory.crs == "EPSG:4326"
    assert inventory.fields["IMB"] == (
        "CODE",
        "BPE_CODE",
        "NB_LOC_RES",
        "NB_LOC_PRO",
        "NB_LOC_TOT",
        "geometry",
    )
    assert "survey/IMB.shp" in inventory.fingerprints
    assert pair.survey_layers["IMB"] is not pair.full_layers["IMB"]


def _assert_code(code: str, action) -> None:
    with pytest.raises(ScenarioError) as exc_info:
        action()
    assert exc_info.value.code == code


def test_missing_layer_is_rejected(source_pair, policy) -> None:
    from cad2gis.survey_scenarios.sources import load_source_pair

    for path in source_pair.survey.glob("ZNRO.*"):
        path.unlink()
    _assert_code("SOURCE_LAYER_MISSING", lambda: load_source_pair(source_pair.survey, source_pair.full, policy))


def test_duplicate_non_empty_code_is_rejected(source_pair, policy) -> None:
    from cad2gis.survey_scenarios.sources import load_source_pair

    path = source_pair.full / "SITE.shp"
    frame = gpd.read_file(path)
    frame.loc[1, "CODE"] = frame.loc[0, "CODE"]
    frame.to_file(path, driver="ESRI Shapefile")
    _assert_code("SOURCE_CODE_DUPLICATE", lambda: load_source_pair(source_pair.survey, source_pair.full, policy))


def test_wrong_configured_count_is_rejected(source_pair, policy) -> None:
    from cad2gis.survey_scenarios.sources import load_source_pair

    wrong = dict(policy.expected_full_counts)
    wrong["SITE"] = 99
    changed = replace(policy, expected_full_counts=MappingProxyType(wrong))
    _assert_code("SOURCE_COUNT_MISMATCH", lambda: load_source_pair(source_pair.survey, source_pair.full, changed))


def test_crs_mismatch_is_rejected(source_pair, policy) -> None:
    from cad2gis.survey_scenarios.sources import load_source_pair

    path = source_pair.full / "IMB.shp"
    gpd.read_file(path).to_crs("EPSG:3857").to_file(path, driver="ESRI Shapefile")
    _assert_code("SOURCE_CRS_MISMATCH", lambda: load_source_pair(source_pair.survey, source_pair.full, policy))


def test_schema_mismatch_is_rejected(source_pair, policy) -> None:
    from cad2gis.survey_scenarios.sources import load_source_pair

    path = source_pair.full / "IMB.shp"
    frame = gpd.read_file(path)
    frame["EXTRA"] = "unexpected"
    frame.to_file(path, driver="ESRI Shapefile")
    _assert_code("SOURCE_SCHEMA_MISMATCH", lambda: load_source_pair(source_pair.survey, source_pair.full, policy))


def test_symlinked_source_layer_is_rejected(source_pair, policy, monkeypatch) -> None:
    from cad2gis.survey_scenarios.sources import load_source_pair

    original = Path.is_symlink

    def reports_one_source_as_symlink(path: Path) -> bool:
        if path == source_pair.survey / "SITE.shp":
            return True
        return original(path)

    monkeypatch.setattr(Path, "is_symlink", reports_one_source_as_symlink)
    _assert_code("SOURCE_PATH_UNSAFE", lambda: load_source_pair(source_pair.survey, source_pair.full, policy))


def test_loaded_frames_are_detached_from_subsequent_reads(source_pair, policy) -> None:
    from cad2gis.survey_scenarios.sources import load_source_pair

    pair = load_source_pair(source_pair.survey, source_pair.full, policy)
    pair.survey_layers["IMB"].loc[0, "CODE"] = "CHANGED-IN-MEMORY"

    assert gpd.read_file(source_pair.survey / "IMB.shp").loc[0, "CODE"] == "IMB-1"
    assert tuple(pair.survey_layers) == BUSINESS_LAYERS


def test_auxiliary_shapefile_does_not_replace_or_block_business_layers(source_pair, policy) -> None:
    from cad2gis.survey_scenarios.sources import load_source_pair

    for sidecar in source_pair.survey.glob("IMB.*"):
        shutil.copy2(sidecar, sidecar.with_name(f"_IMB{sidecar.suffix}"))

    pair = load_source_pair(source_pair.survey, source_pair.full, policy)

    assert len(pair.survey_layers["IMB"]) == 2
    assert "_IMB" not in pair.survey_layers


def test_empty_schema_action_can_filter_nonempty_raw_survey_layer(source_pair, policy) -> None:
    from cad2gis.survey_scenarios.sources import load_source_pair

    path = source_pair.survey / "CABLE.shp"
    gpd.read_file(source_pair.full / "CABLE.shp").to_file(path, driver="ESRI Shapefile")

    pair = load_source_pair(source_pair.survey, source_pair.full, policy)

    assert pair.inventory.survey_counts["CABLE"] == 1
