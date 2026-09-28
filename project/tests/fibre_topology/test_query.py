def test_query_filters_pm_and_searches_codes(topology_package):
    from cad2gis.fibre_topology.query import FibreTopologyQuery

    query = FibreTopologyQuery(topology_package)
    overview = query.overview(pm_code="JAD-MAR-0001")

    assert overview.project_code == "EJA01-MRJ01"
    assert all(edge.ref_pm == "JAD-MAR-0001" for edge in overview.edges)
    assert query.search("1006")[0].object_code == "CDI-JAD-MAR-01-1006"
    assert query.search("jad-mar-0001")[0].object_code == "JAD-MAR-0001"


def test_object_details_and_matrix_keep_unknown_capacity(topology_package):
    from cad2gis.fibre_topology.query import FibreTopologyQuery

    query = FibreTopologyQuery(topology_package)
    details = query.object_details("CTR-JAD-MAR-01-1002")
    matrix = query.fibre_matrix("CDI-JAD-MAR-01-1006")

    assert details.capacity.used_count is None
    assert details.capacity.available_confirmed_count is None
    assert len(matrix.tubes) == 12
    assert len(matrix.tubes[0].fibres) == 12


def test_design_availability_excludes_unknown_reserved_and_conflict(topology_package):
    from cad2gis.fibre_topology.query import FibreTopologyQuery

    result = FibreTopologyQuery(topology_package).design_availability(
        "CDI-JAD-MAR-01-1006"
    )

    assert all(item.service_state == "AVAILABLE_CONFIRMED" for item in result.fibres)
    assert "UNKNOWN" in result.excluded_reasons
    assert not result.fibres


def test_shared_query_results_are_stable_records(topology_package):
    from cad2gis.fibre_topology.query import FibreTopologyQuery

    query = FibreTopologyQuery(topology_package)
    first = query.overview().to_record()
    second = query.overview().to_record()
    trace = query.trace("CDI-JAD-MAR-01-1006:T01:F01", direction="DOWNSTREAM")

    assert first == second
    assert trace.to_record()["members"][-1]["object_code"] == "PBO-JAD-MAR-0001"


def test_quality_query_filters_by_code_severity_kind_and_pm(topology_package):
    from dataclasses import replace

    from cad2gis.fibre_topology.models import QualityIssue
    from cad2gis.fibre_topology.query import FibreTopologyQuery

    issues = (
        QualityIssue(
            "Q1",
            "FIBRE_STATE_COVERAGE_INCOMPLETE",
            "INFO",
            "cable",
            "CDI-JAD-MAR-01-1006",
            "coverage",
        ),
        QualityIssue("Q2", "NB_SPLICES_MISMATCH", "WARNING", "node", "BPE-X", "splice"),
    )
    query = FibreTopologyQuery(replace(topology_package, quality_issues=issues))

    assert [item.issue_id for item in query.quality(code="FIBRE_STATE_COVERAGE_INCOMPLETE")] == ["Q1"]
    assert [item.issue_id for item in query.quality(severity="WARNING")] == ["Q2"]
    assert [item.issue_id for item in query.quality(object_kind="CABLE", pm_code="JAD-MAR-0001")] == ["Q1"]


def test_corridor_segment_query_orders_members_by_selected_cable_measure(
    topology_package,
):
    from dataclasses import replace

    from cad2gis.fibre_topology.models import (
        CorridorSegment,
        CorridorSegmentMember,
        RelationStatus,
    )
    from cad2gis.fibre_topology.query import FibreTopologyQuery

    segments = (
        CorridorSegment("S-LATE", "AA", 6.0, "GEOMETRY_OVERLAP", RelationStatus.CONFIRMED),
        CorridorSegment("S-EARLY", "BB", 4.0, "GEOMETRY_OVERLAP", RelationStatus.CONFIRMED),
    )
    members = (
        CorridorSegmentMember("S-LATE", "CDI-JAD-MAR-01-1006", 0.4, 1.0, "FORWARD", "1"),
        CorridorSegmentMember("S-LATE", "C1008", 0.4, 1.0, "FORWARD", "2"),
        CorridorSegmentMember("S-EARLY", "CDI-JAD-MAR-01-1006", 0.0, 0.4, "FORWARD", "1"),
        CorridorSegmentMember("S-EARLY", "C1012", 0.0, 0.4, "FORWARD", "3"),
    )
    package = replace(
        topology_package,
        dataset=replace(
            topology_package.dataset,
            corridor_segments=segments,
            corridor_segment_members=members,
        ),
    )

    result = FibreTopologyQuery(package).corridor_segments("CDI-JAD-MAR-01-1006")

    assert [item.segment_id for item in result] == ["S-EARLY", "S-LATE"]
    assert [item.selected_member.start_measure for item in result] == [0.0, 0.4]
    assert [
        member.cable_code for member in result[0].members
    ] == ["C1012", "CDI-JAD-MAR-01-1006"]
