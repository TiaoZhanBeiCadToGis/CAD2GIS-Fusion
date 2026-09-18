from __future__ import annotations

import json

import pytest

from cad2gis.review.adapter import (
    ReviewAdapterError,
    load_conversion_dataset,
    load_design_version_dataset,
)
from cad2gis.review.catalog import load_rule_catalog
from tests.review.conftest import sha256


def test_conversion_adapter_loads_detached_layers_and_preserves_hash(review_job):
    source = review_job / "gpkg" / "facts.gpkg"
    before = sha256(source)

    dataset = load_conversion_dataset(review_job, load_rule_catalog("eight_layer"))
    dataset.layers["IMB"].loc[0, "CODE"] = "LOCAL-ONLY"

    assert sha256(source) == before
    assert dataset.input_sha256 == before
    assert dataset.input_version == "review-job"
    assert dataset.layer_counts["IMB"] == 1
    assert dataset.crs_by_layer["CABLE"] == "EPSG:3857"


def test_conversion_adapter_rejects_manifest_path_escape(review_job):
    manifest = review_job / "conversion_manifest.json"
    payload = manifest.read_text(encoding="utf-8").replace(
        "gpkg/facts.gpkg", "../outside.gpkg"
    )
    manifest.write_text(payload, encoding="utf-8")

    with pytest.raises(ReviewAdapterError, match="ARTIFACT_PATH_ESCAPE"):
        load_conversion_dataset(review_job, load_rule_catalog("eight_layer"))


def test_conversion_adapter_reads_pipeline_numbered_artifacts(review_job):
    manifest = review_job / "conversion_manifest.json"
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    payload["artifacts"] = {
        "file_001": "gpkg/facts.gpkg",
        "file_002": "review/facts_review.gpkg",
        "file_003": "audit/review.html",
    }
    manifest.write_text(json.dumps(payload), encoding="utf-8")
    before = sha256(manifest)

    dataset = load_conversion_dataset(review_job, load_rule_catalog("eight_layer"))

    assert dataset.layer_counts["IMB"] == 1
    assert sha256(manifest) == before


def test_conversion_adapter_rejects_ambiguous_numbered_geopackages(review_job):
    manifest = review_job / "conversion_manifest.json"
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    payload["artifacts"] = {
        "file_001": "gpkg/facts.gpkg",
        "file_002": "gpkg/other.gpkg",
    }
    manifest.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(ReviewAdapterError, match="PRIMARY_GPKG_AMBIGUOUS"):
        load_conversion_dataset(review_job, load_rule_catalog("eight_layer"))


def test_design_version_adapter_rejects_unsafe_version_id(review_job):
    with pytest.raises(ReviewAdapterError, match="VERSION_ID_INVALID"):
        load_design_version_dataset(
            review_job, "../outside", load_rule_catalog("eight_layer")
        )
