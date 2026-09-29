"""Probe-only Task 1 archives never become formal converted drawing facts."""

from __future__ import annotations

import hashlib

import geopandas as gpd
import pytest
from shapely.geometry import Point

from scripts import validate_task1_experimental_design as probe


def _write_layer(directory, layer, records):
    gpd.GeoDataFrame(records, geometry="geometry", crs="EPSG:4326").to_file(
        directory / f"{layer}.shp", driver="ESRI Shapefile",
    )


@pytest.fixture
def task1_samples(tmp_path, monkeypatch):
    survey = tmp_path / "survey"
    complete = tmp_path / "complete"
    survey.mkdir()
    complete.mkdir()
    premises = [{
        "CODE": f"I-{index}", "BPE_CODE": f"B-{index}",
        "geometry": Point(index + 1, 1),
    } for index in range(51)]
    _write_layer(survey, "IMB", premises)
    _write_layer(survey, "SITE", [{"CODE": "S-1", "geometry": Point(0, 0)}])
    _write_layer(complete, "IMB", premises)
    _write_layer(complete, "SITE", [
        {"CODE": f"S-{index}", "geometry": Point(index, -2)} for index in range(3)
    ])
    _write_layer(complete, "BOITE", [
        {"CODE": f"B-{index}", "geometry": Point(index + 1, 0)} for index in range(51)
    ])
    survey_archive = tmp_path / "survey.zip"
    complete_archive = tmp_path / "complete.rar"
    survey_archive.write_bytes(b"survey-test-archive")
    complete_archive.write_bytes(b"complete-test-archive")
    monkeypatch.setattr(probe, "ARCHIVE_SHA256", {
        "survey": hashlib.sha256(survey_archive.read_bytes()).hexdigest().upper(),
        "complete": hashlib.sha256(complete_archive.read_bytes()).hexdigest().upper(),
    })
    monkeypatch.setattr(probe, "EXTRACTED_MEMBER_DIGEST", {
        "survey": probe._extracted_member_digest(survey),
        "complete": probe._extracted_member_digest(complete),
    })
    return survey, complete, survey_archive, complete_archive


def test_survey_archive_never_uses_complete_features(task1_samples):
    survey, complete, survey_archive, complete_archive = task1_samples

    result = probe.validate_task1(survey, complete, survey_archive, complete_archive)

    assert result["survey"]["layer_counts"]["BOITE"] == 0
    assert result["survey"]["layer_counts"]["IMB"] == 51
    assert result["survey"]["proposed_lines"] == 51
    assert result["survey"]["endpoint_classes"] == {"SITE": 51}
    assert result["survey"]["route_basis"] == {"GEOMETRY_ONLY": 51}
    assert result["survey"]["source_scope"] == "SURVEY_ONLY"


def test_complete_archive_uses_51_unique_bpe_references(task1_samples):
    survey, complete, survey_archive, complete_archive = task1_samples

    result = probe.validate_task1(survey, complete, survey_archive, complete_archive)

    assert result["complete"]["layer_counts"]["BOITE"] == 51
    assert result["complete"]["unique_bpe_references"] == 51
    assert result["complete"]["proposed_lines"] == 51
    assert result["complete"]["endpoint_classes"] == {"BOITE": 51}
    assert result["complete"]["source_scope"] == "COMPLETE_REFERENCE_ONLY"
    assert "SERVICE_RELATION_UNVERIFIED" in result["complete"]["risk_classes"]


def test_wrong_archive_digest_rejects_probe(task1_samples):
    survey, complete, survey_archive, complete_archive = task1_samples
    complete_archive.write_bytes(b"changed")

    with pytest.raises(ValueError, match="ARCHIVE_SHA256_MISMATCH"):
        probe.validate_task1(survey, complete, survey_archive, complete_archive)


def test_extracted_directory_must_match_archive_attestation(task1_samples):
    survey, complete, survey_archive, complete_archive = task1_samples
    (survey / "IMB.cpg").write_text("LATIN1", encoding="ascii")

    with pytest.raises(ValueError, match="EXTRACTED_MEMBERS_MISMATCH"):
        probe.validate_task1(survey, complete, survey_archive, complete_archive)
