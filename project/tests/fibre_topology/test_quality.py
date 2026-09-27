from cad2gis.fibre_topology.assembler import assemble_topology
from cad2gis.fibre_topology.models import (
    Cable,
    RelationStatus,
    Splice,
    TopologyDataset,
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
