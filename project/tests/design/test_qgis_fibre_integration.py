from cad2gis.fibre_topology.models import (
    Cable,
    ConnectionState,
    CorridorMember,
    CorridorSegment,
    CorridorSegmentMember,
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
            source_feature_id="7",
        ),
        Cable(
            "CDI-JAD-MAR-01-1008",
            "JAD-MAR-0001",
            "BPE-JAD-MAR-1008",
            144,
            ref_pm="JAD-MAR-0001",
            infrastructure_code="UNF-INF-0001",
            source_feature_id="8",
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
        corridor_segments=(
            CorridorSegment(
                "segment-shared",
                "01020000000200000000000000000000000000000000000000000000000000F03F0000000000000000",
                1.0,
                "GEOMETRY_OVERLAP",
                RelationStatus.CONFIRMED,
            ),
        ),
        corridor_segment_members=(
            CorridorSegmentMember("segment-shared", cables[0].cable_code, 0.0, 0.5, "FORWARD", "7"),
            CorridorSegmentMember("segment-shared", cables[1].cable_code, 0.0, 0.5, "FORWARD", "8"),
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
    assert [
        item["display_offset_index"]
        for item in payload["corridor_segments"][0]["members"]
    ] == [-1, 1]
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


def test_qgis_session_exposes_route_rows_and_bidirectional_feature_lookup(tmp_path):
    from qgis_plugin.cad2gis_design.fibre_adapter import FibreTopologySession

    session = FibreTopologySession()
    session.load(_package(tmp_path / "topology"))
    route = session.route_rows("CDI-JAD-MAR-01-1006:T01:F01")

    assert route[0] == {"sequence": 1, "kind": "NODE", "code": "JAD-MAR-0001"}
    assert any(item["code"] == "CDI-JAD-MAR-01-1006" for item in route)
    assert session.feature_id_for_object("CDI-JAD-MAR-01-1006") == 7
    assert session.object_for_feature_id(8) == "CDI-JAD-MAR-01-1008"
    assert session.object_for_feature_id(999) is None


def test_qgis_segment_preview_is_local_and_preview_lifecycle_only_removes_owned_layer(tmp_path):
    from qgis_plugin.cad2gis_design.fibre_adapter import (
        FibreTopologySession,
        PreviewLayerLifecycle,
    )

    session = FibreTopologySession()
    session.load(_package(tmp_path / "topology"))
    previews = session.segment_previews("CDI-JAD-MAR-01-1006")
    removed = []
    lifecycle = PreviewLayerLifecycle()

    assert len(previews) == 1
    assert previews[0]["segment_id"] == "segment-shared"
    assert [item["source_feature_id"] for item in previews[0]["members"]] == ["7", "8"]
    lifecycle.replace("preview-a", removed.append)
    lifecycle.replace("preview-b", removed.append)
    lifecycle.clear(removed.append)

    assert removed == ["preview-a", "preview-b"]
    assert lifecycle.layer_id is None
