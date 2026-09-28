"""Real EJA01-MRJ01 acceptance checks; original competition files stay external."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
import yaml

from cad2gis.fibre_topology.assembler import assemble_topology
from cad2gis.fibre_topology.package import load_topology_package, write_topology_package
from cad2gis.fibre_topology.quality import validate_topology
from cad2gis.fibre_topology.query import FibreTopologyQuery
from cad2gis.fibre_topology.sources import SourcePaths, parse_source_bundle


_REPO_ROOT = Path(__file__).resolve().parents[3]
_CONFIG_PATH = _REPO_ROOT / "project/config/fibre_topology/eja01_mrj01.yaml"


def _configured_reference_root(config: dict) -> Path | None:
    root_config = config["reference_root"]
    env_value = os.environ.get(root_config["environment_variable"])
    candidates = ([Path(env_value)] if env_value else []) + [
        (_REPO_ROOT / item).resolve()
        for item in root_config.get("repository_relative_candidates", [])
    ]
    return next((item for item in candidates if item.is_dir()), None)


@pytest.fixture(scope="module")
def eja01_config() -> dict:
    assert _CONFIG_PATH.is_file(), "EJA01-MRJ01 topology config is required"
    return yaml.safe_load(_CONFIG_PATH.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def eja01_source_paths(eja01_config: dict) -> SourcePaths:
    reference_root = _configured_reference_root(eja01_config)
    if reference_root is None:
        pytest.skip(
            "Set CAD2GIS_EJA01_MRJ01_REFERENCE_ROOT or place the external "
            "EJA01-MRJ01 reference directory beside the repository"
        )
    workbooks = eja01_config["workbooks"]
    gis_path = (reference_root / eja01_config["gis"]["path_from_reference_root"]).resolve()
    paths = SourcePaths(
        gis_path=gis_path,
        routes_optiques=reference_root / workbooks["routes_optiques"],
        plans_de_boite=reference_root / workbooks["plans_de_boite"],
        plan_de_baie=reference_root / workbooks["plan_de_baie"],
        synoptique=reference_root / workbooks["synoptique"],
    )
    missing = [str(value) for value in vars(paths).values() if not value.exists()]
    if missing:
        pytest.skip(f"External EJA01-MRJ01 sources are incomplete: {missing}")
    return paths


@pytest.fixture(scope="module")
def eja01_package(eja01_source_paths: SourcePaths, tmp_path_factory):
    dataset = assemble_topology(
        parse_source_bundle(eja01_source_paths), project_code="EJA01-MRJ01"
    )
    directory = tmp_path_factory.mktemp("eja01-mrj01") / "topology"
    issues = validate_topology(dataset)
    write_topology_package(dataset, directory, quality_issues=issues)
    return directory, load_topology_package(directory)


def test_eja01_mrj01_baseline_keeps_known_unknowns(eja01_package):
    _, package = eja01_package
    query = FibreTopologyQuery(package)

    assert len(package.dataset.cables) == 120
    assert len(package.dataset.fibres) == 5_184
    assert {item.code for item in query.overview().pm_nodes} >= {
        "JAD-MAR-0001",
        "JAD-MAR-0002",
    }
    transport = query.object_details("CTR-JAD-MAR-01-1002").capacity
    assert transport.used_count is None
    assert transport.available_confirmed_count is None


def test_eja01_mrj01_keeps_the_five_shared_distribution_cables_distinct(eja01_package):
    _, package = eja01_package
    query = FibreTopologyQuery(package)
    expected = {
        "CDI-JAD-MAR-01-1006",
        "CDI-JAD-MAR-01-1008",
        "CDI-JAD-MAR-01-1010",
        "CDI-JAD-MAR-01-1012",
        "CDI-JAD-MAR-01-1013",
    }

    segments = query.corridor_segments("CDI-JAD-MAR-01-1006")

    assert segments
    assert any(
        expected.issubset({member.cable_code for member in segment.members})
        for segment in segments
    )


def test_eja01_mrj01_capacity_and_trace_baselines(eja01_package):
    _, package = eja01_package
    query = FibreTopologyQuery(package)

    cable_1006 = query.object_details("CDI-JAD-MAR-01-1006").capacity
    cable_0013 = query.object_details("CDI-JAD-MAR-01-0013").capacity
    ledger_1006 = query.capacity_ledger("CDI-JAD-MAR-01-1006")
    ledger_0013 = query.capacity_ledger("CDI-JAD-MAR-01-0013")
    assert (cable_1006.capacity, cable_1006.used_count) == (144, 122)
    assert cable_0013.available_confirmed_count is None
    assert cable_0013.unknown_count == 12
    assert (
        ledger_1006.service.in_service_count,
        ledger_1006.service.reserved_count,
        ledger_1006.service.available_confirmed_count,
        ledger_1006.service.unknown_count,
    ) == (122, 22, 0, 0)
    assert ledger_1006.connection.spliced_count == 144
    assert (
        ledger_0013.service.in_service_count,
        ledger_0013.service.reserved_count,
        ledger_0013.service.available_confirmed_count,
        ledger_0013.service.unknown_count,
    ) == (10, 2, 0, 12)

    trace = query.trace("CDI-JAD-MAR-01-1006:T01:F01")
    assert trace.status.value == "COMPLETE"
    assert [item.object_code for item in trace.members] == [
        "JAD-MAR-0001",
        "CDI-JAD-MAR-01-1006",
        "BPE-JAD-MAR-1006",
        "CDI-JAD-MAR-01-1007",
        "BPE-JAD-MAR-1007",
        "CDI-JAD-MAR-01-0009",
        "PBO-JAD-MAR-0009",
    ]


def test_core_api_and_qgis_views_are_consistent(eja01_package, monkeypatch):
    from fastapi.testclient import TestClient
    from qgis_plugin.cad2gis_design.fibre_adapter import FibreTopologySession
    from services import conversion_api

    package_dir, package = eja01_package
    job_root = package_dir.parent
    output_root = job_root.parent
    (job_root / "job.json").write_text(
        json.dumps({"job_id": job_root.name, "status": "completed"}),
        encoding="utf-8",
    )
    monkeypatch.setattr(conversion_api, "OUTPUT_ROOT", output_root)
    client = TestClient(conversion_api.app)
    core = FibreTopologyQuery(package).object_details("CDI-JAD-MAR-01-0013").to_record()

    response = client.get(
        f"/jobs/{job_root.name}/topology/objects/CDI-JAD-MAR-01-0013"
    )
    assert response.status_code == 200, response.text
    api = response.json()
    session = FibreTopologySession()
    session.load(package_dir)
    before = session.package_fingerprint
    qgis = session.select_object("CDI-JAD-MAR-01-0013")
    session.corridor_preview("CDI-JAD-MAR-01-1006")

    assert api["capacity"] == core["capacity"]
    assert qgis["capacity_summary"] == core["capacity"]
    assert session.package_fingerprint == before
    assert not session.dirty
