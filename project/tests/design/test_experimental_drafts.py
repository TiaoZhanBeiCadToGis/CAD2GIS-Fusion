"""Experimental batches stay isolated from formal converted assets."""

from __future__ import annotations

import json
from copy import deepcopy
from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor
from zipfile import ZipFile

import geopandas as gpd
import pytest

from cad2gis.design.workspace import DesignWorkspace, DesignWorkspaceError
from cad2gis.design.gap_analysis import analyze_engineering_gaps
from cad2gis.design.experimental import build_experimental_completion_scenario
from cad2gis.design.experimental_store import _qgis_python
from cad2gis.design.experimental_store import write_experimental_draft
from shapely.geometry import LineString
from .test_design_workspace import LAYER_RECORDS, _sha256, job_dir as _job_dir_fixture
from tests.test_design_api import design_api as _design_api_fixture


@pytest.fixture
def job_dir(tmp_path):
    return _job_dir_fixture.__wrapped__(tmp_path)


@pytest.fixture
def design_api(tmp_path, monkeypatch):
    yield from _design_api_fixture.__wrapped__(tmp_path, monkeypatch)


def _prepared(job_dir):
    workspace = DesignWorkspace.open(job_dir)
    workspace.analyze()
    scenario = workspace.generate_experimental_scenario()
    selected = [scenario.candidate_objects[0].candidate_id]
    return workspace, scenario, selected


def _commit(workspace, scenario, selected, preview):
    return workspace.create_experimental_draft(
        scenario.scenario_id, selected, actor="TL", reason="Visual batch review",
        expected_source_sha256=preview["source_gpkg_sha256"],
        expected_revision=preview["revision"],
    )


def test_draft_contains_only_selected_lines_and_audit_fields(job_dir):
    workspace, scenario, selected = _prepared(job_dir)
    drafts = workspace.design_dir / "experimental" / "drafts"
    preview = workspace.preview_experimental_draft(scenario.scenario_id, selected)
    assert not drafts.exists()
    assert preview["selected_count"] == 1
    assert preview["revision"] == 0
    assert preview["endpoint_basis_counts"] == {"SOURCE_BPE_CODE": 1}
    assert preview["blocked_premises"] == []

    result = _commit(workspace, scenario, selected, preview)
    directory = job_dir / result["path"]
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    geojson = json.loads((directory / "proposals.geojson").read_text(encoding="utf-8"))
    proposal_gpkg = gpd.read_file(directory / "proposals.gpkg", layer="DESIGN_PROPOSAL")
    audit = json.loads((directory / "audit.json").read_text(encoding="utf-8"))

    assert result["status"] == "EXPERIMENTAL"
    assert manifest["engineering_approval"] == "NOT_ENGINEERING_APPROVED"
    assert manifest["selected_candidate_ids"] == selected
    assert manifest["actor"] == "TL" and manifest["reason"] == "Visual batch review"
    assert manifest["source_gpkg_sha256"] == preview["source_gpkg_sha256"]
    assert len(geojson["features"]) == len(proposal_gpkg) == 1
    assert geojson["features"][0]["properties"]["candidate_id"] == selected[0]
    assert proposal_gpkg.iloc[0]["candidate_id"] == selected[0]
    assert "files" in manifest and "proposals.gpkg" in manifest["files"]
    assert audit["actor"] == "TL" and audit["selected_candidate_ids"] == selected
    if _qgis_python() is not None:
        assert manifest["qgz_status"] == "CREATED", manifest["qgz_message"]
        with ZipFile(directory / "proposal.qgz") as archive:
            qgs = archive.read(next(name for name in archive.namelist() if name.endswith(".qgs")))
        assert b"source_facts.gpkg" in qgs
        assert b"proposals.gpkg" in qgs
        assert str(job_dir).encode() not in qgs


def test_unselected_candidate_does_not_leak_into_draft(job_dir):
    workspace, scenario, selected = _prepared(job_dir)
    other = deepcopy(scenario.candidate_objects[0])
    other.candidate_id = "CAND-EXP-UNSELECTED"
    other.proposed_geometry = LineString([(8, 2), (9, 2)])
    scenario.candidate_objects.append(other)
    package, _conversion, _profile = workspace._load_or_freeze_input()

    result = write_experimental_draft(
        workspace.root, workspace.fact_gpkg, package, scenario, selected,
        actor="TL", reason="Select only one of two",
    )
    directory = job_dir / result["path"]
    assert result["selected_candidate_ids"] == selected
    assert len(gpd.read_file(directory / "proposals.gpkg", layer="DESIGN_PROPOSAL")) == 1
    assert "CAND-EXP-UNSELECTED" not in (directory / "proposals.geojson").read_text(encoding="utf-8")


def test_unverified_recorded_crs_does_not_stamp_proposal_gpkg(job_dir):
    workspace = DesignWorkspace.open(job_dir)
    workspace.analyze()
    package, _conversion, profile = workspace._load_or_freeze_input()
    package = replace(package, manifest=replace(package.manifest, crs_status="UNVERIFIED"))
    inventory = analyze_engineering_gaps(package, profile)
    scenario = build_experimental_completion_scenario(package, inventory, profile)
    result = write_experimental_draft(
        workspace.root, workspace.fact_gpkg, package, scenario,
        [scenario.candidate_objects[0].candidate_id], actor="TL", reason="CRS review pending",
    )

    directory = job_dir / result["path"]
    assert result["spatial_status"] == "GEOREFERENCE_CANDIDATE"
    assert result["recorded_output_crs"] == "EPSG:32631"
    assert gpd.read_file(directory / "proposals.gpkg", layer="DESIGN_PROPOSAL").crs is None


@pytest.mark.parametrize("selection", [[], ["bad-id"], ["DUP", "DUP"]])
def test_empty_duplicate_cross_scenario_ids_fail_atomically(job_dir, selection):
    workspace, scenario, selected = _prepared(job_dir)
    if selection == ["DUP", "DUP"]:
        selection = selected * 2
    with pytest.raises(DesignWorkspaceError, match="EXPERIMENTAL_SELECTION_INVALID"):
        workspace.preview_experimental_draft(scenario.scenario_id, selection)
    assert not (workspace.design_dir / "experimental" / "drafts").exists()


def test_changed_source_rejects_batch_without_partial_dir(job_dir):
    workspace, scenario, selected = _prepared(job_dir)
    preview = workspace.preview_experimental_draft(scenario.scenario_id, selected)
    with workspace.fact_gpkg.open("ab") as stream:
        stream.write(b"changed")
    with pytest.raises(DesignWorkspaceError, match="STALE_DESIGN_INPUT|SOURCE_FACTS_CHANGED"):
        _commit(workspace, scenario, selected, preview)
    assert not (workspace.design_dir / "experimental" / "drafts").exists()


def test_formal_source_hash_and_eight_layers_unchanged(job_dir):
    workspace, scenario, selected = _prepared(job_dir)
    before = _sha256(workspace.fact_gpkg)
    preview = workspace.preview_experimental_draft(scenario.scenario_id, selected)
    _commit(workspace, scenario, selected, preview)

    assert _sha256(workspace.fact_gpkg) == before
    assert set(gpd.list_layers(workspace.fact_gpkg)["name"]) == set(LAYER_RECORDS)
    assert not workspace.scenarios_dir.exists()
    assert not workspace.versions_dir.exists()
    assert not workspace.reviews_dir.exists()


def test_draft_map_reopens_selected_lines_after_original_source_changes(job_dir):
    workspace, scenario, selected = _prepared(job_dir)
    preview = workspace.preview_experimental_draft(scenario.scenario_id, selected)
    draft = _commit(workspace, scenario, selected, preview)
    with workspace.fact_gpkg.open("ab") as stream:
        stream.write(b"source changed after independent draft")

    reopened = workspace.experimental_draft_map(draft["draft_id"])

    assert reopened["draft_id"] == draft["draft_id"]
    assert reopened["source_gpkg_sha256"] == preview["source_gpkg_sha256"]
    assert [item["properties"]["candidate_id"] for item in reopened["proposals"]["features"]] == selected
    assert {item["properties"]["layer"] for item in reopened["context"]["features"]} == {
        "SITE", "BOITE", "IMB", "CABLE", "INFRASTRUCTURE",
    }


def test_qgz_failure_is_reported_without_false_file_claim(job_dir, monkeypatch):
    from cad2gis.design import experimental_store

    workspace, scenario, selected = _prepared(job_dir)
    monkeypatch.setattr(experimental_store, "build_experimental_qgz", lambda *a, **kw: (False, "QGIS unavailable"))
    preview = workspace.preview_experimental_draft(scenario.scenario_id, selected)
    result = _commit(workspace, scenario, selected, preview)
    manifest = json.loads((job_dir / result["path"] / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["qgz_status"] == "UNAVAILABLE"
    assert "proposal.qgz" not in manifest["files"]
    assert not (job_dir / result["path"] / "proposal.qgz").exists()
    assert (job_dir / result["path"] / "proposals.gpkg").exists()


def test_concurrent_stale_batch_is_rejected(job_dir):
    workspace, scenario, selected = _prepared(job_dir)
    preview = workspace.preview_experimental_draft(scenario.scenario_id, selected)

    def submit():
        try:
            return _commit(workspace, scenario, selected, preview)
        except DesignWorkspaceError as exc:
            return exc.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: submit(), range(2)))
    assert sum(isinstance(item, dict) for item in results) == 1
    assert results.count("EXPERIMENTAL_REVISION_CONFLICT") == 1
    assert len(list((workspace.design_dir / "experimental" / "drafts").glob("DRAFT-*"))) == 1


def test_api_rejects_geometry_and_commits_one_batch(design_api):
    client, _api, job_id = design_api
    assert client.post(f"/jobs/{job_id}/design/analyze").status_code == 200
    generated = client.post(f"/jobs/{job_id}/design/experimental/scenarios", json={}).json()
    scenario = generated["generated_experimental_scenario"]
    selected = [scenario["candidate_objects"][0]["candidate_id"]]
    route = f"/jobs/{job_id}/design/experimental/drafts"
    request = {"scenario_id": scenario["scenario_id"], "selected_candidate_ids": selected}
    assert client.post(route + "/preview", json={**request, "geometry": {}}).status_code == 400
    preview_response = client.post(route + "/preview", json=request)
    assert preview_response.status_code == 200, preview_response.text
    preview = preview_response.json()
    response = client.post(route, json={
        **request, "actor": "TL", "reason": "Batch review",
        "expected_source_sha256": preview["source_gpkg_sha256"],
        "expected_revision": preview["revision"],
    })
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "EXPERIMENTAL"
    draft_id = response.json()["draft_id"]
    listed = client.get(route)
    reopened = client.get(f"{route}/{draft_id}/map")
    assert listed.status_code == 200, listed.text
    assert [item["draft_id"] for item in listed.json()["drafts"]] == [draft_id]
    assert reopened.status_code == 200, reopened.text
    assert [item["properties"]["candidate_id"] for item in reopened.json()["proposals"]["features"]] == selected
