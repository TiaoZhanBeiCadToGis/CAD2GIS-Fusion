from dataclasses import replace

from cad2gis.fibre_topology.models import (
    ConnectionState,
    EvidenceRef,
    RelationStatus,
    ServiceState,
    make_fibre_id,
)
from cad2gis.fibre_topology.sources import RawRoute, RawRouteSegment, parse_source_bundle


def test_exact_splice_becomes_confirmed_and_keeps_evidence(source_paths):
    from cad2gis.fibre_topology.assembler import assemble_topology

    dataset = assemble_topology(parse_source_bundle(source_paths), project_code="EJA01-MRJ01")
    upstream = make_fibre_id("CDI-JAD-MAR-01-1006", 1, 1)
    downstream = make_fibre_id("CDI-JAD-MAR-01-0001", 1, 1)
    splice = dataset.splice_by_endpoints(f"{upstream}:B", f"{downstream}:A")

    assert splice.node_code == "BPE-JAD-MAR-1006"
    assert splice.status is RelationStatus.CONFIRMED
    assert len(dataset.evidence_for("splice", splice.splice_id)) == 1


def test_route_and_bay_observations_create_independent_fibre_states(source_paths):
    from cad2gis.fibre_topology.assembler import assemble_topology

    dataset = assemble_topology(parse_source_bundle(source_paths), project_code="EJA01-MRJ01")
    in_service = dataset.fibre(make_fibre_id("CDI-JAD-MAR-01-1006", 1, 1))
    untouched = dataset.fibre(make_fibre_id("CDI-JAD-MAR-01-1006", 12, 12))

    assert in_service.service_state is ServiceState.IN_SERVICE
    assert in_service.connection_state is ConnectionState.SPLICED
    assert in_service.certainty is RelationStatus.CONFIRMED
    assert untouched.service_state is ServiceState.UNKNOWN
    assert not untouched.is_available_for_design


def test_conflicting_route_evidence_does_not_choose_a_winner(source_paths):
    from cad2gis.fibre_topology.assembler import assemble_topology

    bundle = parse_source_bundle(source_paths)
    original = bundle.routes[0]
    original_segment = original.segments[0]
    conflict_evidence = EvidenceRef(
        evidence_id="conflict-stocked-route",
        source_kind="ROUTE_OPTIQUE_SEGMENT",
        source_file="conflict.xlsx",
        sheet_name="Routes_Optiques",
        cell_range="G99:I99",
        raw_value="STOCKEE",
        normalized_value="STOCKEE",
    )
    conflicting_segment = RawRouteSegment(
        cable_code=original_segment.cable_code,
        tube_no=original_segment.tube_no,
        fibre_no=original_segment.fibre_no,
        state="STOCKEE",
        node_code=original_segment.node_code,
        evidence=conflict_evidence,
    )
    conflicting_route = RawRoute(
        route_id="conflicting-route",
        pm_code=original.pm_code,
        destination=None,
        segments=(conflicting_segment,),
        terminal_state=None,
        evidence=replace(conflict_evidence, evidence_id="conflict-route-row"),
    )
    conflicting_bundle = replace(
        bundle,
        routes=bundle.routes + (conflicting_route,),
        evidence=bundle.evidence + (conflict_evidence, conflicting_route.evidence),
    )

    dataset = assemble_topology(conflicting_bundle, project_code="EJA01-MRJ01")
    fibre_id = make_fibre_id("CDI-JAD-MAR-01-1006", 1, 1)
    fibre = dataset.fibre(fibre_id)

    assert fibre.service_state is ServiceState.UNKNOWN
    assert fibre.certainty is RelationStatus.CONFLICT
    assert dataset.issues_for(fibre_id)[0].code == "CONFLICTING_FIBRE_STATE"
    assert len(dataset.evidence_for("fibre", fibre_id)) >= 2


def test_assembly_is_stable_when_source_order_changes(source_paths):
    from cad2gis.fibre_topology.assembler import assemble_topology

    bundle = parse_source_bundle(source_paths)
    forward = assemble_topology(bundle, project_code="EJA01-MRJ01")
    reverse = assemble_topology(
        replace(
            bundle,
            cables=tuple(reversed(bundle.cables)),
            splices=tuple(reversed(bundle.splices)),
            routes=tuple(reversed(bundle.routes)),
        ),
        project_code="EJA01-MRJ01",
    )

    assert forward.dataset_id == reverse.dataset_id
    assert forward.fibres == reverse.fibres
    assert forward.splices == reverse.splices
    assert forward.corridor_segments == reverse.corridor_segments
    assert forward.corridor_segment_members == reverse.corridor_segment_members


def test_assembly_builds_local_overlap_from_cable_geometry(source_paths):
    from cad2gis.fibre_topology.assembler import assemble_topology

    dataset = assemble_topology(parse_source_bundle(source_paths), project_code="EJA01-MRJ01")

    shared = [
        segment
        for segment in dataset.corridor_segments
        if {
            member.cable_code
            for member in dataset.corridor_segment_members
            if member.segment_id == segment.segment_id
        }
        == {"CTR-JAD-MAR-01-1002", "CDI-JAD-MAR-01-1006"}
    ]
    assert len(shared) == 1
    assert round(shared[0].length_m, 3) == 111319.491
    assert next(
        cable for cable in dataset.cables if cable.cable_code == "CDI-JAD-MAR-01-1006"
    ).geometry_crs == "EPSG:4326"
