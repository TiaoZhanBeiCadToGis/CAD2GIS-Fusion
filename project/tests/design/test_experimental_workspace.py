"""Frozen experimental scenarios expose only traceable map geometry."""

from __future__ import annotations

from dataclasses import replace

import pandas as pd
import pytest

from cad2gis.design.gap_analysis import analyze_engineering_gaps
from cad2gis.design.experimental import build_experimental_completion_scenario
from cad2gis.design.experimental_store import experimental_map_payload
from cad2gis.design.workspace import DesignWorkspace, DesignWorkspaceError
from cad2gis.design.writers import load_candidate_package

from .test_design_workspace import _sha256, job_dir as _job_dir_fixture
from .test_network_graph import routing_profile, supported_package
from tests.test_design_api import design_api as _design_api_fixture


@pytest.fixture
def job_dir(tmp_path):
    return _job_dir_fixture.__wrapped__(tmp_path)


@pytest.fixture
def design_api(tmp_path, monkeypatch):
    yield from _design_api_fixture.__wrapped__(tmp_path, monkeypatch)


def test_generate_is_idempotent_and_source_unchanged(job_dir):
    workspace = DesignWorkspace.open(job_dir)
    workspace.analyze()
    source = workspace.fact_gpkg
    before = _sha256(source)

    first = workspace.generate_experimental_scenario()
    second = workspace.generate_experimental_scenario()

    assert first.to_record() == second.to_record()
    assert len(first.candidate_objects) == 1
    assert _sha256(source) == before
    experimental_path = workspace.design_dir / "experimental" / "scenarios" / first.scenario_id
    assert load_candidate_package(experimental_path).scenarios[0].to_record() == first.to_record()
    assert not workspace.scenarios_dir.exists()
    assert not workspace.versions_dir.exists()


def test_map_contains_only_context_and_proposals(job_dir):
    workspace = DesignWorkspace.open(job_dir)
    workspace.analyze()
    scenario = workspace.generate_experimental_scenario()

    payload = workspace.experimental_map(scenario.scenario_id)

    assert set(payload) == {"scenario_id", "source_gpkg_sha256", "spatial_status", "output_crs", "recorded_output_crs", "context", "proposals"}
    assert payload["source_gpkg_sha256"] == _sha256(workspace.fact_gpkg)
    assert {item["properties"]["layer"] for item in payload["context"]["features"]} == {
        "SITE", "BOITE", "IMB", "CABLE", "INFRASTRUCTURE",
    }
    assert len(payload["proposals"]["features"]) == 1
    line = payload["proposals"]["features"][0]
    assert line["geometry"]["type"] == "LineString"
    assert line["properties"]["candidate_id"] == scenario.candidate_objects[0].candidate_id
    assert line["properties"]["route_basis"] == "GEOMETRY_ONLY"
    assert "CAPACITY_UNVERIFIED" in line["properties"]["risk_flags"]


def test_relative_space_never_claims_real_basemap_or_meters():
    package = supported_package(crs=None, crs_status="UNVERIFIED")
    package = replace(package, manifest=replace(package.manifest, output_crs=None))
    profile = routing_profile()
    inventory = analyze_engineering_gaps(package, profile)
    scenario = build_experimental_completion_scenario(package, inventory, profile)

    payload = experimental_map_payload(package, scenario)

    assert payload["spatial_status"] == "RELATIVE_SPACE"
    assert payload["output_crs"] is None
    assert len(payload["proposals"]["features"]) == 1
    assert "length_m" not in payload["proposals"]["features"][0]["properties"]


def test_recorded_but_unverified_crs_is_provenance_not_map_claim():
    package = supported_package(crs="EPSG:32631", crs_status="OUTPUT_CRS_RECORDED")
    profile = routing_profile()
    inventory = analyze_engineering_gaps(package, profile)
    scenario = build_experimental_completion_scenario(package, inventory, profile)

    payload = experimental_map_payload(package, scenario)

    assert scenario.spatial_status.value == "GEOREFERENCE_CANDIDATE"
    assert payload["output_crs"] is None
    assert payload["recorded_output_crs"] == "EPSG:32631"


def test_map_uses_source_handle_when_code_is_missing():
    package = supported_package()
    package.layers["CABLE"].loc[0, "CODE"] = pd.NA
    profile = routing_profile()
    inventory = analyze_engineering_gaps(package, profile)
    scenario = build_experimental_completion_scenario(package, inventory, profile)

    payload = experimental_map_payload(package, scenario)

    cable = next(item for item in payload["context"]["features"] if item["properties"]["layer"] == "CABLE")
    assert cable["properties"]["object_id"] == "CABLE:HC-ROOT"


def test_stale_source_and_unsafe_scenario_id_rejected(job_dir):
    workspace = DesignWorkspace.open(job_dir)
    workspace.analyze()
    scenario = workspace.generate_experimental_scenario()
    with pytest.raises(DesignWorkspaceError, match="SCENARIO_ID_INVALID"):
        workspace.experimental_map("../outside")

    with workspace.fact_gpkg.open("ab") as stream:
        stream.write(b"source-changed")
    with pytest.raises(DesignWorkspaceError, match="STALE_DESIGN_INPUT|SOURCE_FACTS_CHANGED"):
        workspace.experimental_map(scenario.scenario_id)


def test_api_rejects_arbitrary_client_geometry(design_api):
    client, _api, job_id = design_api
    assert client.post(f"/jobs/{job_id}/design/analyze").status_code == 200

    rejected = client.post(
        f"/jobs/{job_id}/design/experimental/scenarios",
        json={"geometry": {"type": "LineString", "coordinates": [[0, 0], [1, 1]]}},
    )
    accepted = client.post(f"/jobs/{job_id}/design/experimental/scenarios", json={})

    assert rejected.status_code == 400
    assert accepted.status_code == 200, accepted.text
    scenario_id = accepted.json()["generated_experimental_scenario"]["scenario_id"]
    mapped = client.get(f"/jobs/{job_id}/design/experimental/scenarios/{scenario_id}/map")
    assert mapped.status_code == 200, mapped.text
    assert len(mapped.json()["proposals"]["features"]) == 1
