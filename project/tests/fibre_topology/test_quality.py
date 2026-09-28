from cad2gis.fibre_topology.assembler import assemble_topology
from cad2gis.fibre_topology.models import (
    Cable,
    ConnectionState,
    Fibre,
    RelationStatus,
    ServiceState,
    Splice,
    TopologyDataset,
    make_fibre_id,
)
from cad2gis.fibre_topology.sources import parse_source_bundle


def test_blank_usage_remains_unknown_not_zero_or_available(source_paths):
    from cad2gis.fibre_topology.quality import summarize_cable_capacity

    dataset = assemble_topology(parse_source_bundle(source_paths), project_code="EJA01-MRJ01")
    summary = summarize_cable_capacity(dataset, "CTR-JAD-MAR-01-1002")

    assert summary.capacity == 24
    assert summary.used_count is None
    assert summary.available_confirmed_count is None
    assert summary.unknown_count == 24
    assert not summary.design_eligible


def test_splice_summary_keeps_source_and_derived_values():
    from cad2gis.fibre_topology.quality import summarize_boite_splices

    splices = tuple(
        Splice(
            splice_id=f"S{index:03d}",
            node_code="BPE-JAD-MAR-1006",
            endpoint_a_id=f"A{index}",
            endpoint_b_id=f"B{index}",
            status=RelationStatus.CONFIRMED,
        )
        for index in range(82)
    )
    dataset = TopologyDataset(
        dataset_id="splice-summary",
        schema_version="1.0",
        project_code="TEST",
        source_digest="digest",
        splices=splices,
        node_attributes={"BPE-JAD-MAR-1006": {"NB_SPLICES": 84}},
    )

    summary = summarize_boite_splices(dataset, "BPE-JAD-MAR-1006")
    assert summary.source_value == 84
    assert summary.derived_value == 82
    assert summary.difference == -2
    assert "NB_SPLICES_MISMATCH" in summary.issue_codes


def test_validation_reports_capacity_overflow_without_rewriting_value():
    from cad2gis.fibre_topology.quality import validate_topology

    dataset = TopologyDataset(
        dataset_id="overflow",
        schema_version="1.0",
        project_code="TEST",
        source_digest="digest",
        cables=(Cable("C1", "A", "B", 24, used=30, available=None),),
    )

    issues = validate_topology(dataset)
    assert [item.code for item in issues] == ["CABLE_USAGE_EXCEEDS_CAPACITY"]
    assert dataset.cables[0].used == 30


def _ledger_dataset(cable_code, states, connection_states):
    fibres = tuple(
        Fibre(
            fibre_id=make_fibre_id(cable_code, (index - 1) // 12 + 1, (index - 1) % 12 + 1),
            cable_code=cable_code,
            tube_no=(index - 1) // 12 + 1,
            fibre_no=(index - 1) % 12 + 1,
            global_no=index,
            service_state=service_state,
            connection_state=connection_state,
            certainty=(
                RelationStatus.UNKNOWN
                if service_state is ServiceState.UNKNOWN
                else RelationStatus.CONFIRMED
            ),
        )
        for index, (service_state, connection_state) in enumerate(
            zip(states, connection_states), start=1
        )
    )
    return TopologyDataset(
        dataset_id=f"ledger-{cable_code}",
        schema_version="1.1",
        project_code="TEST",
        source_digest="digest",
        cables=(Cable(cable_code, "SITE", "BPE", len(states), used=None, available=0),),
        fibres=fibres,
    )


def test_capacity_ledger_keeps_service_and_connection_accounts_independent():
    from cad2gis.fibre_topology.quality import summarize_capacity_ledger

    dataset = _ledger_dataset(
        "C1006",
        (ServiceState.IN_SERVICE,) * 122 + (ServiceState.RESERVED,) * 22,
        (ConnectionState.SPLICED,) * 144,
    )

    ledger = summarize_capacity_ledger(dataset, "C1006")

    assert ledger.capacity == 144
    assert ledger.service.in_service_count == 122
    assert ledger.service.reserved_count == 22
    assert ledger.service.available_confirmed_count == 0
    assert ledger.service.unknown_count == 0
    assert ledger.service.coverage_ratio == 1.0
    assert ledger.connection.spliced_count == 144
    assert ledger.connection.unknown_count == 0
    assert ledger.connection.coverage_ratio == 1.0


def test_capacity_ledger_preserves_twelve_unknown_fibres_for_0013():
    from cad2gis.fibre_topology.quality import summarize_capacity_ledger

    dataset = _ledger_dataset(
        "C0013",
        (ServiceState.IN_SERVICE,) * 10
        + (ServiceState.RESERVED,) * 2
        + (ServiceState.UNKNOWN,) * 12,
        (ConnectionState.TERMINATED,) * 10
        + (ConnectionState.STORED,) * 2
        + (ConnectionState.UNKNOWN,) * 12,
    )

    ledger = summarize_capacity_ledger(dataset, "C0013")

    assert ledger.service.in_service_count == 10
    assert ledger.service.reserved_count == 2
    assert ledger.service.available_confirmed_count == 0
    assert ledger.service.unknown_count == 12
    assert ledger.service.coverage_ratio == 0.5
    assert ledger.connection.terminated_count == 10
    assert ledger.connection.stored_count == 2
    assert ledger.connection.unknown_count == 12
    assert ledger.connection.coverage_ratio == 0.5
    assert not ledger.design_eligible
