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
