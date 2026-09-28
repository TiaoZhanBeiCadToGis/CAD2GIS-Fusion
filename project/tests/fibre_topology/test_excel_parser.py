from dataclasses import replace

import geopandas as gpd

from cad2gis.fibre_topology.sources import parse_source_bundle


def test_parser_preserves_blank_usage_and_field_evidence(source_paths):
    bundle = parse_source_bundle(source_paths)
    cable = bundle.cables_by_code["CTR-JAD-MAR-01-1002"]

    assert cable.capacity == 24
    assert cable.used is None
    assert cable.available is None
    assert cable.origin == "BPE-JAD-MAR-1003"
    assert cable.extremity == "JAD-MAR-0002"
    assert cable.evidence["capacity"].field_name == "CAPACITE"
    assert cable.evidence["capacity"].source_kind == "GIS_FIELD"
    boite = bundle.nodes_by_code["BPE-JAD-MAR-1006"]
    assert boite.nb_splices == 1
    assert boite.evidence["nb_splices"].field_name == "NB_SPLICES"


def test_shapefile_directory_selects_shp_not_sidecar(source_paths, tmp_path):
    shape_dir = tmp_path / "Shape"
    shape_dir.mkdir()
    frame = gpd.read_file(source_paths.gis_path, layer="CABLE")
    frame.to_file(shape_dir / "CABLE.shp")

    bundle = parse_source_bundle(replace(source_paths, gis_path=shape_dir))

    assert "CDI-JAD-MAR-01-1006" in bundle.cables_by_code


def test_plan_de_baie_maps_position_without_inventing_splice(source_paths):
    bundle = parse_source_bundle(source_paths)
    item = next(
        record
        for record in bundle.terminations
        if record.tray_code == "TDI01-MRJ01-A" and record.tray_position == 1
    )

    assert (item.tray_code, item.tray_position, item.tube_no, item.fibre_no) == (
        "TDI01-MRJ01-A",
        1,
        1,
        1,
    )
    assert item.cable_code == "CDI-JAD-MAR-01-1006"
    assert item.evidence.sheet_name == "Plan Baie"

    merged_item = next(
        record
        for record in bundle.terminations
        if record.tray_code == "TDI01-MRJ01-B" and record.tray_position == 1
    )
    assert (merged_item.cable_code, merged_item.tube_no, merged_item.fibre_no) == (
        "CDI-JAD-MAR-01-1006",
        3,
        1,
    )


def test_plan_de_boite_extracts_exact_splice_with_cell_evidence(source_paths):
    bundle = parse_source_bundle(source_paths)

    assert len(bundle.splices) == 1
    splice = bundle.splices[0]
    assert (
        splice.node_code,
        splice.cable_a,
        splice.tube_a,
        splice.fibre_a,
        splice.cable_b,
        splice.tube_b,
        splice.fibre_b,
    ) == (
        "BPE-JAD-MAR-1006",
        "CDI-JAD-MAR-01-1006",
        1,
        1,
        "CDI-JAD-MAR-01-0001",
        1,
        1,
    )
    assert splice.evidence.cell_range == "A15:G15"
    assert len(bundle.fibre_states) == 1
    state = bundle.fibre_states[0]
    assert (
        state.node_code,
        state.cable_code,
        state.tube_no,
        state.fibre_no,
        state.state,
    ) == (
        "PBO-JAD-MAR-0001",
        "CDI-JAD-MAR-01-0001",
        1,
        1,
        "ABONNE",
    )


def test_routes_optique_keeps_ordered_segments_and_states(source_paths):
    bundle = parse_source_bundle(source_paths)
    route = bundle.routes[0]

    assert route.pm_code == "JAD-MAR-0001"
    assert route.destination == "PBO-JAD-MAR-0001"
    assert [(item.cable_code, item.state) for item in route.segments] == [
        ("CDI-JAD-MAR-01-1006", "PASSAGE"),
        ("CDI-JAD-MAR-01-0001", "EPISSURE"),
    ]
    assert route.terminal_state == "ABONNE"
    assert [(item.tube_no, item.fibre_no) for item in route.segments] == [
        (1, 1),
        (None, None),
    ]

    stocked = bundle.routes[1]
    assert stocked.destination is None
    assert [(item.cable_code, item.state) for item in stocked.segments] == [
        ("CDI-JAD-MAR-01-1006", "STOCKEE"),
        ("CDI-JAD-MAR-01-1007", "STOCKEE"),
        ("CDI-JAD-MAR-01-0009", "STOCKEE"),
    ]
    assert stocked.terminal_state is None
