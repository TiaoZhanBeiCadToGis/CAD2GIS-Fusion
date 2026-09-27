from cad2gis.fibre_topology.models import (
    Cable,
    ConnectionState,
    CorridorMember,
    Fibre,
    FibreEndpoint,
    RelationStatus,
    ServiceState,
    TopologyDataset,
    make_fibre_id,
)
from cad2gis.fibre_topology.package import write_topology_package


def _package(directory):
    cables = (
        Cable(
            "CDI-JAD-MAR-01-1006",
            "JAD-MAR-0001",
            "BPE-JAD-MAR-1006",
            144,
            ref_pm="JAD-MAR-0001",
            infrastructure_code="UNF-INF-0001",
        ),
        Cable(
            "CDI-JAD-MAR-01-1008",
            "JAD-MAR-0001",
            "BPE-JAD-MAR-1008",
            144,
            ref_pm="JAD-MAR-0001",
            infrastructure_code="UNF-INF-0001",
        ),
    )
    fibres = []
    endpoints = []
    for cable in cables:
        for global_no in range(1, 145):
            tube_no = (global_no - 1) // 12 + 1
            fibre_no = (global_no - 1) % 12 + 1
            fibre_id = make_fibre_id(cable.cable_code, tube_no, fibre_no)
            fibres.append(
                Fibre(
                    fibre_id,
                    cable.cable_code,
                    tube_no,
                    fibre_no,
                    global_no,
                    ServiceState.UNKNOWN,
                    ConnectionState.UNKNOWN,
                    RelationStatus.UNKNOWN,
                )
            )
            endpoints.extend(
                (
                    FibreEndpoint(
                        f"{fibre_id}:A",
                        fibre_id,
                        "ORIGIN",
                        cable.origin,
                        RelationStatus.CONFIRMED,
                    ),
                    FibreEndpoint(
                        f"{fibre_id}:B",
                        fibre_id,
                        "EXTREMITY",
                        cable.extremity,
                        RelationStatus.CONFIRMED,
                    ),
                )
            )
    dataset = TopologyDataset(
        dataset_id="qgis-fibre",
        schema_version="1.0",
        project_code="EJA01-MRJ01",
        source_digest="qgis-source",
        cables=cables,
        fibres=tuple(fibres),
        endpoints=tuple(endpoints),
        corridor_members=(
            CorridorMember("UNF-INF-0001", cables[0].cable_code, "UNF-INF-0001"),
            CorridorMember("UNF-INF-0001", cables[1].cable_code, "UNF-INF-0001"),
        ),
    )
    write_topology_package(dataset, directory)
    return directory


def test_qgis_session_selects_pm_object_and_fibre_without_mutation(tmp_path):
    from qgis_plugin.cad2gis_design.fibre_adapter import FibreTopologySession

    package_dir = _package(tmp_path / "topology")
    session = FibreTopologySession()
    session.load(package_dir)
    overview = session.select_pm("JAD-MAR-0001")
    payload = session.select_object("CDI-JAD-MAR-01-1006")
    trace = session.select_fibre("CDI-JAD-MAR-01-1006:T01:F01")

    assert overview["selected_pm"] == "JAD-MAR-0001"
    assert payload["capacity"] == 144
    assert len(payload["fibre_matrix"]["tubes"]) == 12
    assert trace["members"]
    assert not session.dirty


def test_corridor_preview_offsets_are_display_only(tmp_path):
    from qgis_plugin.cad2gis_design.fibre_adapter import FibreTopologySession

    package_dir = _package(tmp_path / "topology")
    session = FibreTopologySession()
    session.load(package_dir)
    before = session.package_fingerprint
    preview = session.corridor_preview("CDI-JAD-MAR-01-1006")

    assert len(preview["members"]) == 2
    assert [item["display_offset_index"] for item in preview["members"]] == [-1, 1]
    assert session.package_fingerprint == before
    assert not session.dirty


def test_qgis_session_search_and_evidence_view_are_plain_records(tmp_path):
    from qgis_plugin.cad2gis_design.fibre_adapter import FibreTopologySession

    session = FibreTopologySession()
    session.load(_package(tmp_path / "topology"))

    assert session.search("1006")[0]["object_code"] == "CDI-JAD-MAR-01-1006"
    assert session.select_object("CDI-JAD-MAR-01-1006")["evidence"] == []
