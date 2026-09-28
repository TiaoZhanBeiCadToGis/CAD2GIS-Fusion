from cad2gis.fibre_topology.assembler import assemble_topology
from cad2gis.fibre_topology.models import (
    Cable,
    ConnectionState,
    CorridorMember,
    Fibre,
    FibreEndpoint,
    RelationStatus,
    RouteStatus,
    ServiceState,
    Splice,
    Termination,
    TopologyDataset,
    make_fibre_id,
)
from cad2gis.fibre_topology.sources import parse_source_bundle
from shapely.geometry import LineString


def _fibre(cable_code):
    fibre_id = make_fibre_id(cable_code, 1, 1)
    return Fibre(
        fibre_id=fibre_id,
        cable_code=cable_code,
        tube_no=1,
        fibre_no=1,
        global_no=1,
        service_state=ServiceState.IN_SERVICE,
        connection_state=ConnectionState.SPLICED,
        certainty=RelationStatus.CONFIRMED,
    )


def _endpoint(fibre_id, role, node):
    return FibreEndpoint(
        endpoint_id=f"{fibre_id}:{role}",
        fibre_id=fibre_id,
        end_role="ORIGIN" if role == "A" else "EXTREMITY",
        node_code=node,
        status=RelationStatus.CONFIRMED,
    )


def test_trace_returns_ordered_end_to_end_members(source_paths):
    from cad2gis.fibre_topology.graph import build_fibre_graph, trace_fibre

    dataset = assemble_topology(parse_source_bundle(source_paths), project_code="EJA01-MRJ01")
    graph = build_fibre_graph(dataset)
    result = trace_fibre(
        graph,
        make_fibre_id("CDI-JAD-MAR-01-1006", 1, 1),
        direction="DOWNSTREAM",
    )

    assert result.status is RouteStatus.COMPLETE
    assert [item.object_code for item in result.members] == [
        "JAD-MAR-0001",
        "CDI-JAD-MAR-01-1006",
        "BPE-JAD-MAR-1006",
        "CDI-JAD-MAR-01-0001",
        "PBO-JAD-MAR-0001",
    ]


def test_overlap_never_merges_cable_identity():
    from cad2gis.fibre_topology.graph import build_physical_graph, find_corridor_members

    cables = tuple(
        Cable(code, "SITE", f"BPE-{code}", 144, infrastructure_code="UNF-INF-0001")
        for code in ("C1006", "C1008", "C1010")
    )
    dataset = TopologyDataset(
        dataset_id="overlap",
        schema_version="1.0",
        project_code="TEST",
        source_digest="digest",
        cables=cables,
        corridor_members=tuple(
            CorridorMember("UNF-INF-0001", cable.cable_code, "UNF-INF-0001")
            for cable in cables
        ),
    )

    members = find_corridor_members(dataset, "UNF-INF-0001")
    assert [item.cable_code for item in members] == ["C1006", "C1008", "C1010"]
    assert len(build_physical_graph(dataset).edges) == 3


def test_trace_stops_on_multiple_confirmed_next_hops():
    from cad2gis.fibre_topology.graph import build_fibre_graph, trace_fibre

    cables = (
        Cable("C1", "SITE", "BPE", 1),
        Cable("C2", "BPE", "PBO-2", 1),
        Cable("C3", "BPE", "PBO-3", 1),
    )
    fibres = tuple(_fibre(item.cable_code) for item in cables)
    endpoints = tuple(
        endpoint
        for fibre, cable in zip(fibres, cables)
        for endpoint in (
            _endpoint(fibre.fibre_id, "A", cable.origin),
            _endpoint(fibre.fibre_id, "B", cable.extremity),
        )
    )
    splices = (
        Splice("S1", "BPE", f"{fibres[0].fibre_id}:B", f"{fibres[1].fibre_id}:A", status=RelationStatus.CONFIRMED),
        Splice("S2", "BPE", f"{fibres[0].fibre_id}:B", f"{fibres[2].fibre_id}:A", status=RelationStatus.CONFIRMED),
    )
    dataset = TopologyDataset(
        dataset_id="fork",
        schema_version="1.0",
        project_code="TEST",
        source_digest="digest",
        cables=cables,
        fibres=fibres,
        endpoints=endpoints,
        splices=splices,
    )

    result = trace_fibre(build_fibre_graph(dataset), fibres[0].fibre_id, direction="DOWNSTREAM")
    assert result.status is RouteStatus.AMBIGUOUS
    assert result.stop_reason == "MULTIPLE_CONFIRMED_NEXT_HOPS"


def test_trace_detects_cycle():
    from cad2gis.fibre_topology.graph import build_fibre_graph, trace_fibre

    cables = (Cable("C1", "N1", "N2", 1), Cable("C2", "N2", "N1", 1))
    fibres = tuple(_fibre(item.cable_code) for item in cables)
    endpoints = tuple(
        endpoint
        for fibre, cable in zip(fibres, cables)
        for endpoint in (
            _endpoint(fibre.fibre_id, "A", cable.origin),
            _endpoint(fibre.fibre_id, "B", cable.extremity),
        )
    )
    dataset = TopologyDataset(
        dataset_id="cycle",
        schema_version="1.0",
        project_code="TEST",
        source_digest="digest",
        cables=cables,
        fibres=fibres,
        endpoints=endpoints,
        splices=(
            Splice("S1", "N2", f"{fibres[0].fibre_id}:B", f"{fibres[1].fibre_id}:A", status=RelationStatus.CONFIRMED),
            Splice("S2", "N1", f"{fibres[1].fibre_id}:B", f"{fibres[0].fibre_id}:A", status=RelationStatus.CONFIRMED),
        ),
    )

    result = trace_fibre(build_fibre_graph(dataset), fibres[0].fibre_id, direction="DOWNSTREAM")
    assert result.status is RouteStatus.CONFLICT
    assert result.stop_reason == "CYCLE_DETECTED"


def test_confirmed_abonne_termination_stops_before_internal_passage():
    from cad2gis.fibre_topology.graph import build_fibre_graph, trace_fibre

    cable = Cable("C1", "BPE", "PBO-1", 24)
    first = _fibre("C1")
    second_id = make_fibre_id("C1", 2, 1)
    second = Fibre(
        fibre_id=second_id,
        cable_code="C1",
        tube_no=2,
        fibre_no=1,
        global_no=13,
        service_state=ServiceState.UNKNOWN,
        connection_state=ConnectionState.SPLICED,
        certainty=RelationStatus.CONFIRMED,
    )
    endpoints = (
        _endpoint(first.fibre_id, "A", "BPE"),
        _endpoint(first.fibre_id, "B", "PBO-1"),
        _endpoint(second.fibre_id, "A", "BPE"),
        _endpoint(second.fibre_id, "B", "PBO-1"),
    )
    dataset = TopologyDataset(
        dataset_id="pbo-passage",
        schema_version="1.0",
        project_code="TEST",
        source_digest="digest",
        cables=(cable,),
        fibres=(first, second),
        endpoints=endpoints,
        splices=(
            Splice(
                "PASSAGE",
                "PBO-1",
                f"{first.fibre_id}:B",
                f"{second.fibre_id}:B",
                status=RelationStatus.CONFIRMED,
            ),
        ),
        terminations=(
            Termination(
                "ABONNE",
                f"{first.fibre_id}:B",
                "PBO-1",
                terminal_kind="ABONNE",
                status=RelationStatus.CONFIRMED,
            ),
        ),
    )

    result = trace_fibre(build_fibre_graph(dataset), first.fibre_id, direction="DOWNSTREAM")
    assert result.status is RouteStatus.COMPLETE
    assert [item.object_code for item in result.members] == ["BPE", "C1", "PBO-1"]


def _cable_with_geometry(code, coordinates, infrastructure=None, geometry_crs=None):
    return Cable(
        code,
        "SITE",
        f"BPE-{code}",
        144,
        infrastructure_code=infrastructure,
        geometry_wkb_hex=LineString(coordinates).wkb_hex,
        source_feature_id=code,
        geometry_crs=geometry_crs,
    )


def test_corridor_segments_split_five_shared_cables_where_they_branch():
    from cad2gis.fibre_topology.graph import build_corridor_segments

    cables = (
        _cable_with_geometry("C1006", [(0, 0), (4, 0), (10, 0)], "INF-A"),
        _cable_with_geometry("C1008", [(0, 0), (4, 0), (10, 0)], "INF-A"),
        _cable_with_geometry("C1010", [(0, 0), (4, 0), (10, 0)], "INF-A"),
        _cable_with_geometry("C1012", [(0, 0), (4, 0), (4, 6)], "INF-B"),
        _cable_with_geometry("C1013", [(0, 0), (4, 0), (4, -6)], "INF-B"),
    )
    dataset = TopologyDataset(
        dataset_id="five-way",
        schema_version="1.1",
        project_code="TEST",
        source_digest="digest",
        cables=cables,
    )

    segments, members = build_corridor_segments(
        dataset, minimum_length=0.001, snap_tolerance=0.0
    )

    by_length = {round(item.length_m, 3): item for item in segments}
    assert sorted(by_length) == [4.0, 6.0]
    assert {
        item.cable_code
        for item in members
        if item.segment_id == by_length[4.0].segment_id
    } == {"C1006", "C1008", "C1010", "C1012", "C1013"}
    assert {
        item.cable_code
        for item in members
        if item.segment_id == by_length[6.0].segment_id
    } == {"C1006", "C1008", "C1010"}


def test_corridor_segments_ignore_point_contacts_and_disjoint_lines():
    from cad2gis.fibre_topology.graph import build_corridor_segments

    dataset = TopologyDataset(
        dataset_id="contacts",
        schema_version="1.1",
        project_code="TEST",
        source_digest="digest",
        cables=(
            _cable_with_geometry("C1", [(0, 0), (1, 0)]),
            _cable_with_geometry("C2", [(1, 0), (2, 0)]),
            _cable_with_geometry("C3", [(0, 2), (1, 2)]),
        ),
    )

    segments, members = build_corridor_segments(dataset)

    assert segments == ()
    assert members == ()


def test_corridor_segment_length_is_metres_for_geographic_crs():
    from cad2gis.fibre_topology.graph import build_corridor_segments

    dataset = TopologyDataset(
        dataset_id="wgs84-length",
        schema_version="1.1",
        project_code="TEST",
        source_digest="digest",
        cables=(
            _cable_with_geometry("C1", [(0, 0), (0.001, 0)], geometry_crs="EPSG:4326"),
            _cable_with_geometry("C2", [(0, 0), (0.001, 0)], geometry_crs="EPSG:4326"),
        ),
    )

    segments, _ = build_corridor_segments(dataset)

    assert len(segments) == 1
    assert round(segments[0].length_m, 3) == 111.319


def test_geographic_corridor_minimum_length_is_compared_in_metres():
    from cad2gis.fibre_topology.graph import build_corridor_segments

    dataset = TopologyDataset(
        dataset_id="wgs84-short-coordinate-range",
        schema_version="1.1",
        project_code="TEST",
        source_digest="digest",
        cables=(
            _cable_with_geometry("C1", [(0, 0), (0.00001, 0)], geometry_crs="EPSG:4326"),
            _cable_with_geometry("C2", [(0, 0), (0.00001, 0)], geometry_crs="EPSG:4326"),
        ),
    )

    segments, _ = build_corridor_segments(dataset, minimum_length=0.001)

    assert len(segments) == 1
    assert segments[0].length_m > 1
