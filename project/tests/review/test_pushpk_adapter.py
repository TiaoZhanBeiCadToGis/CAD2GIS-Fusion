from __future__ import annotations

import json
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

import geopandas as gpd
import pytest
from cad2gis.review.catalog import load_rule_catalog
from cad2gis.review.engine import ReviewEngine
from cad2gis.review.pushpk import PushPkAdapterError, load_pushpk_dataset
from shapely.geometry import Point


def _tree_hash(root: Path) -> str:
    digest = sha256()
    for path in sorted(item for item in root.rglob("*") if item.is_file()):
        digest.update(path.relative_to(root).as_posix().encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


def _catalog():
    catalog = load_rule_catalog("pushpk")
    settings = {
        **catalog.settings,
        "object_id_fields": {"Address": "OBJECT_ID"},
        "photo_required_types": ["Address"],
        "attachment_candidate_fields": {"Address": ["Foto1"]},
    }
    return replace(catalog, settings=settings)


@pytest.fixture
def pushpk_fixture(tmp_path: Path) -> Path:
    root = tmp_path / "pushpk"
    root.mkdir()
    (root / "project.qgz").write_bytes(b"synthetic qgis project fixture")
    gpd.GeoDataFrame(
        [
            {
                "OBJECT_ID": "A-1",
                "Foto1": "attachments/A-1.jpg",
                "geometry": Point(500000, 5700000),
            }
        ],
        crs="EPSG:25832",
    ).to_file(root / "native.gpkg", layer="Address", driver="GPKG")
    attachments = root / "attachments"
    attachments.mkdir()
    (attachments / "A-1.jpg").write_bytes(b"synthetic image fixture")
    (root / "attachments.json").write_text(json.dumps({
        "schema_version": "1.0",
        "attachments": [{
            "object_type": "Address", "object_id": "A-1",
            "path": "attachments/A-1.jpg",
        }],
    }), encoding="utf-8")
    (root / "inventory.json").write_text(json.dumps({
        "schema_version": "1.0",
        "items": [{"object_type": "Address", "object_id": "A-1"}],
    }), encoding="utf-8")
    return root


def test_pushpk_adapter_preserves_native_layers_crs_and_attachments(pushpk_fixture) -> None:
    before = _tree_hash(pushpk_fixture)
    dataset = load_pushpk_dataset(pushpk_fixture, _catalog())

    assert dataset.manifest["source_kind"] == "PUSHPK"
    assert dataset.crs_by_layer["Address"] == "EPSG:25832"
    assert "Address" in dataset.layers
    assert dataset.manifest["attachments"]
    assert dataset.manifest["attachments"][0]["relation_status"] == "ACCEPTED"
    assert dataset.manifest["attachments"][0]["relation_reason"] == "EXACT_MANIFEST_LINK"
    assert dataset.manifest["attachment_candidates"] == [
        {
            "object_type": "Address",
            "object_id": "A-1",
            "source_field": "Foto1",
            "source_value": "attachments/A-1.jpg",
            "relation_status": "CANDIDATE",
            "relation_reason": "NATIVE_FIELD_REFERENCE_REQUIRES_CONFIRMATION",
        }
    ]
    assert dataset.manifest["qgis_projects"] == ["project.qgz"]
    assert _tree_hash(pushpk_fixture) == before

    run = ReviewEngine().run(dataset, _catalog())
    assert {item.rule_id for item in run.evaluations} == {"DOC-001", "DOC-002", "DOC-003"}
    assert all(item.status.value == "PASS" for item in run.evaluations)


def test_pushpk_rejects_attachment_escape(pushpk_fixture) -> None:
    manifest = pushpk_fixture / "attachments.json"
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    payload["attachments"][0]["path"] = "../../outside.jpg"
    manifest.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(PushPkAdapterError, match="ATTACHMENT_PATH_ESCAPE"):
        load_pushpk_dataset(pushpk_fixture, _catalog())


def test_unconfirmed_profile_mapping_never_fabricates_document_failure(pushpk_fixture) -> None:
    dataset = load_pushpk_dataset(pushpk_fixture, load_rule_catalog("pushpk"))
    run = ReviewEngine().run(dataset, load_rule_catalog("pushpk"))

    statuses = {item.rule_id: item.status.value for item in run.evaluations}
    assert statuses["DOC-001"] in {"NOT_APPLICABLE", "UNVERIFIABLE"}
    assert statuses["DOC-003"] == "UNVERIFIABLE"


def test_missing_in_root_attachment_is_a_document_finding(pushpk_fixture) -> None:
    (pushpk_fixture / "attachments" / "A-1.jpg").unlink()

    dataset = load_pushpk_dataset(pushpk_fixture, _catalog())
    run = ReviewEngine().run(dataset, _catalog())

    evaluation = next(item for item in run.evaluations if item.rule_id == "DOC-002")
    assert evaluation.status.value == "FAIL"
    assert evaluation.finding_ids
    assert dataset.manifest["attachments"][0]["relation_status"] == "UNRESOLVED"
    assert dataset.manifest["attachments"][0]["relation_reason"] == "FILE_MISSING"


def test_duplicate_explicit_attachment_links_remain_unresolved(pushpk_fixture) -> None:
    manifest = pushpk_fixture / "attachments.json"
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    payload["attachments"].append(dict(payload["attachments"][0]))
    manifest.write_text(json.dumps(payload), encoding="utf-8")

    dataset = load_pushpk_dataset(pushpk_fixture, _catalog())

    assert {item["relation_status"] for item in dataset.manifest["attachments"]} == {
        "UNRESOLVED"
    }
    assert {item["relation_reason"] for item in dataset.manifest["attachments"]} == {
        "DUPLICATE_MANIFEST_LINK"
    }


def test_repository_profile_exposes_only_candidate_eight_layer_mappings():
    catalog = load_rule_catalog("pushpk")

    assert catalog.settings["object_id_fields"]["address"] == "KLSID"
    assert (
        catalog.settings["candidate_layer_mappings"]["Fremdleitung"]
        == "CONSTRUCTION_CONSTRAINT"
    )
