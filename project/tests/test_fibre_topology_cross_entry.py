import json

from fastapi.testclient import TestClient

from cad2gis.fibre_topology.models import (
    Cable,
    ConnectionState,
    Fibre,
    RelationStatus,
    ServiceState,
    TopologyDataset,
    make_fibre_id,
)
from cad2gis.fibre_topology.package import load_topology_package, write_topology_package
from cad2gis.fibre_topology.quality import validate_topology
from cad2gis.fibre_topology.query import FibreTopologyQuery
from qgis_plugin.cad2gis_design.fibre_adapter import FibreTopologySession


def _cross_entry_package(directory):
    cables = (
        Cable("CDI-JAD-MAR-01-1006", "JAD-MAR-0001", "BPE-JAD-MAR-1006", 144, 122, 22, ref_pm="JAD-MAR-0001", source_feature_id="6"),
        Cable("CDI-JAD-MAR-01-0013", "BPE-JAD-MAR-1008", "PBO-JAD-MAR-0013", 24, 10, 0, ref_pm="JAD-MAR-0001", source_feature_id="13"),
        Cable("CTR-JAD-MAR-01-1002", "BPE-JAD-MAR-1003", "JAD-MAR-0002", 24, ref_pm="JAD-MAR-0001", source_feature_id="2"),
    )
    fibres = []
    for global_no in range(1, 145):
        fibres.append(
            Fibre(
                make_fibre_id(cables[0].cable_code, (global_no - 1) // 12 + 1, (global_no - 1) % 12 + 1),
                cables[0].cable_code,
                (global_no - 1) // 12 + 1,
                (global_no - 1) % 12 + 1,
                global_no,
                ServiceState.IN_SERVICE if global_no <= 122 else ServiceState.RESERVED,
                ConnectionState.SPLICED,
                RelationStatus.CONFIRMED,
            )
        )
    for global_no in range(1, 25):
        fibres.append(
            Fibre(
                make_fibre_id(cables[1].cable_code, (global_no - 1) // 12 + 1, (global_no - 1) % 12 + 1),
                cables[1].cable_code,
                (global_no - 1) // 12 + 1,
                (global_no - 1) % 12 + 1,
                global_no,
                ServiceState.IN_SERVICE if global_no <= 10 else ServiceState.RESERVED if global_no <= 12 else ServiceState.UNKNOWN,
                ConnectionState.SPLICED,
                RelationStatus.CONFIRMED,
            )
        )
    dataset = TopologyDataset(
        dataset_id="cross-entry",
        schema_version="1.1",
        project_code="EJA01-MRJ01",
        source_digest="cross-entry",
        cables=cables,
        fibres=tuple(fibres),
    )
    write_topology_package(dataset, directory, quality_issues=validate_topology(dataset))
    return directory


def test_core_api_and_qgis_use_identical_ledgers_for_fixed_objects(tmp_path, monkeypatch):
    from services import conversion_api

    job = tmp_path / "cross-entry-job"
    package_dir = _cross_entry_package(job / "topology")
    (job / "job.json").write_text(
        json.dumps({"job_id": job.name, "status": "completed"}), encoding="utf-8"
    )
    monkeypatch.setattr(conversion_api, "OUTPUT_ROOT", tmp_path)
    client = TestClient(conversion_api.app)
    query = FibreTopologyQuery(load_topology_package(package_dir))
    qgis = FibreTopologySession()
    qgis.load(package_dir)

    for code in (
        "CDI-JAD-MAR-01-1006",
        "CDI-JAD-MAR-01-0013",
        "CTR-JAD-MAR-01-1002",
    ):
        core = query.object_details(code).to_record()
        response = client.get(f"/jobs/{job.name}/topology/objects/{code}")
        assert response.status_code == 200
        api = response.json()
        desktop = qgis.select_object(code)
        assert api["capacity_ledger"] == core["capacity_ledger"]
        assert desktop["capacity_ledger"] == core["capacity_ledger"]

    ledger_1006 = query.capacity_ledger("CDI-JAD-MAR-01-1006")
    ledger_0013 = query.capacity_ledger("CDI-JAD-MAR-01-0013")
    ledger_1002 = query.capacity_ledger("CTR-JAD-MAR-01-1002")
    assert (ledger_1006.service.in_service_count, ledger_1006.service.reserved_count, ledger_1006.service.unknown_count) == (122, 22, 0)
    assert (ledger_0013.service.in_service_count, ledger_0013.service.reserved_count, ledger_0013.service.unknown_count) == (10, 2, 12)
    assert ledger_1002.service.unknown_count == 24
