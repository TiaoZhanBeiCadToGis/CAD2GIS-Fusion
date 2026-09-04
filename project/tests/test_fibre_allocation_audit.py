from shapely.geometry import LineString, Point

from cad2gis.fibre_allocation_audit import (
    _table_records,
    apply_schematic_fibre_fields,
    audit_fibre_allocations,
    parse_fibre_range,
)
from cad2gis.field_evidence import evidence_for
from fusion_test_helpers import feature


def test_parse_fibre_range_rejects_invalid_or_reversed_values():
    assert parse_fibre_range("FO 1-12") == (1, 12)
    assert parse_fibre_range("0-12") is None
    assert parse_fibre_range("12-1") is None
    assert parse_fibre_range("24 FO") is None


def test_code_first_allocation_requires_range_and_codes_in_same_record(make_text):
    cable = feature("CABLE", "C1", LineString([(0, 0), (1, 0)]), {
        "CODE": "CAB-001", "CAPACITE": 24,
    })
    boite = feature("BOITE", "B1", Point(1, 0), {"CODE": "PBO-001"})
    record = make_text("T1", "TABLE", "CAB-001 PBO-001 FO 1-12", 0, 0)

    result = audit_fibre_allocations([record], [cable, boite])

    assert result["candidates"][0]["cable_code"] == "CAB-001"
    assert result["candidates"][0]["downstream_code"] == "PBO-001"
    assert result["candidates"][0]["range_start"] == 1
    assert result["candidates"][0]["range_end"] == 12
    assert len(result["candidates"][0]["candidate_id"]) == 16


def test_allocation_never_cross_joins_separate_records(make_text):
    cable = feature("CABLE", "C1", LineString([(0, 0), (1, 0)]), {
        "CODE": "CAB-001", "CAPACITE": 24,
    })
    boite = feature("BOITE", "B1", Point(1, 0), {"CODE": "PBO-001"})
    records = [
        make_text("T1", "TABLE", "CAB-001 PBO-001", 0, 0),
        make_text("T2", "TABLE", "FO 1-12", 0, 1),
    ]

    result = audit_fibre_allocations(records, [cable, boite])

    assert result["candidates"] == []
    assert {item["reason"] for item in result["unresolved"]} == {
        "MISSING_RANGE", "MISSING_EXACT_OBJECT_CODES",
    }


def test_allocation_rejects_range_above_confirmed_capacity(make_text):
    cable = feature("CABLE", "C1", LineString([(0, 0), (1, 0)]), {
        "CODE": "CAB-001", "CAPACITE": 12,
    })
    boite = feature("BOITE", "B1", Point(1, 0), {"CODE": "PBO-001"})
    record = make_text("T1", "TABLE", "CAB-001 PBO-001 FO 1-24", 0, 0)

    result = audit_fibre_allocations([record], [cable, boite])

    assert result["candidates"] == []
    assert result["unresolved"][0]["reason"] == "RANGE_EXCEEDS_CAPACITY"


def test_allocation_does_not_truncate_fractional_capacity(make_text):
    cable = feature("CABLE", "C1", LineString([(0, 0), (1, 0)]), {
        "CODE": "CAB-001", "CAPACITE": 12.5,
    })
    boite = feature("BOITE", "B1", Point(1, 0), {"CODE": "PBO-001"})
    record = make_text("T1", "TABLE", "CAB-001 PBO-001 FO 1-12", 0, 0)

    result = audit_fibre_allocations([record], [cable, boite])

    assert result["candidates"] == []
    assert result["unresolved"][0]["reason"] == "MISSING_CABLE_CAPACITY"


def test_schematic_table_backfills_main_and_distribution_cable_ranges(make_text):
    main = feature("CABLE", "MAIN", LineString([(0, 0), (1, 0)]), {
        "CODE": "CDI-NET-0001", "CAPACITE": 144,
        "ORIGINE": "NET", "EXTREMITE": "BPE-NET-01",
    })
    first_distribution = feature(
        "CABLE", "D1", LineString([(1, 0), (2, 0)]), {
            "CODE": "CDI-NET-0002", "CAPACITE": 48,
            "ORIGINE": "BPE-NET-01", "EXTREMITE": "PBO-NET-241",
        },
    )
    second_distribution = feature(
        "CABLE", "D2", LineString([(1, 0), (2, 1)]), {
            "CODE": "CDI-NET-0003", "CAPACITE": 48,
            "ORIGINE": "BPE-NET-01", "EXTREMITE": "PBO-NET-231",
        },
    )
    role = {"layout_role": "SCHEMATIC"}
    values = [
        ("H1", "Port ODF", 0, 10),
        ("H2", "Distribution-1", 1, 10),
        ("H3", "Distribution-2", 2, 10),
        ("H4", "Slimbox", 3, 10),
        ("C0", "Cable 01 144FO", -1, 8),
        ("R11", "1-12", 0, 9), ("R12", "1-12", 1, 9),
        ("R13", "1-12", 2, 9), ("R14", "PB0242", 3, 9),
        ("R21", "13-36", 0, 8), ("R22", "13-36", 1, 8),
        ("R23", "13-36", 2, 8), ("R24", "PB0241", 3, 8),
        ("R31", "37-48", 0, 7), ("R32", "37-48", 1, 7),
        ("R33", "1-12", 2, 7), ("R34", "PB0232", 3, 7),
        ("R41", "49-72", 0, 6), ("R42", "49-72", 1, 6),
        ("R43", "13-36", 2, 6), ("R44", "PB0231", 3, 6),
        ("R51", "73-144", 0, 5), ("R52", "73-144", 1, 5),
        ("R54", "Stump", 3, 5),
    ]
    annotations = [
        make_text(handle, "TABLE", text, x, y, block_attrs=role)
        for handle, text, x, y in values
    ]

    result = apply_schematic_fibre_fields(
        annotations, [main, first_distribution, second_distribution],
    )

    assert result["applied"] == 3
    assert (main.fixed_props["NB_FIBRE_UTIL"], main.fixed_props["NB_FIBRE_DISP"]) == (72, 72)
    assert (
        first_distribution.fixed_props["NB_FIBRE_UTIL"],
        first_distribution.fixed_props["NB_FIBRE_DISP"],
    ) == (36, 12)
    assert (
        second_distribution.fixed_props["NB_FIBRE_UTIL"],
        second_distribution.fixed_props["NB_FIBRE_DISP"],
    ) == (36, 12)
    assert main.fixed_props["FIBRE_ALLOCATION_SOURCE"] == "SCHEMATIC_TABLE_EXACT_TOPOLOGY_JOIN"
    for cable in (main, first_distribution, second_distribution):
        for field in ("NB_FIBRE_UTIL", "NB_FIBRE_DISP"):
            evidence = evidence_for(cable, field)
            assert evidence is not None
            assert evidence.evidence_level == "TOPOLOGY_STRICT"
            assert evidence.rule_id == "SCHEMATIC_TABLE_EXACT_TOPOLOGY_JOIN"
            assert evidence.source_refs


def test_real_layout_table_role_and_below_column_cable_label_are_supported(make_text):
    main = feature("CABLE", "MAIN", LineString([(0, 0), (1, 0)]), {
        "CODE": "CDI-NET-0001", "CAPACITE": 144,
        "EXTREMITE": "BPE-NET-01",
    })
    distribution = feature("CABLE", "D1", LineString([(1, 0), (2, 0)]), {
        "CODE": "CDI-NET-0002", "CAPACITE": 48,
        "EXTREMITE": "PBO-NET-242",
    })
    role = {"layout_role": "TABLE"}
    values = [
        ("H1", "Port ODF", 0.0, 10.0),
        ("H2", "Distribution-1", 1.0, 10.0),
        ("H3", "Distribution-2", 2.0, 10.0),
        ("H4", "Slimbox", 3.0, 10.0),
        ("R11", "1-12", 0.0, 9.0),
        ("R12", "1-12", 1.0, 9.0),
        ("R13", "1-12", 2.0, 9.0),
        ("R14", "PBO242", 3.0, 9.0),
        # The source drawing places the cable label below the populated rows,
        # aligned with the Port ODF column instead of to the table's left.
        ("C0", "Cable 01 144FO", 0.0, 7.8),
        # A repeated downstream schematic label can be inside the broad table
        # envelope; the closest label below this header owns this table.
        ("C1", "Cable 01 144FO", 0.0, 3.0),
    ]
    annotations = [
        make_text(handle, "TABLE", text, x, y, block_attrs=role)
        for handle, text, x, y in values
    ]

    result = apply_schematic_fibre_fields(annotations, [main, distribution])

    assert result["tables"] == 1
    assert result["applied"] == 2
    assert main.fixed_props["NB_FIBRE_UTIL"] == 12
    assert distribution.fixed_props["NB_FIBRE_UTIL"] == 12


def test_adjacent_vertical_schematic_tables_do_not_share_rows(make_text):
    role = {"layout_role": "SCHEMATIC_ZONE"}
    values = []
    for prefix, cable_number, header_y, pbo in (
        ("A", 1, 10.0, "PBO242"),
        ("B", 2, 2.0, "PBO142"),
    ):
        values.extend([
            (prefix + "H1", "Port ODF", 0.0, header_y),
            (prefix + "H2", "Distribution-1", 1.0, header_y),
            (prefix + "H3", "Distribution-2", 2.0, header_y),
            # Real CAD text baselines differ slightly across header cells.
            (prefix + "H4", "Slimbox", 3.0, header_y + 0.2),
            (prefix + "R1", "1-12", 0.0, header_y - 1.0),
            (prefix + "R2", "1-12", 1.0, header_y - 1.0),
            (prefix + "R3", "1-12", 2.0, header_y - 1.0),
            (prefix + "R4", pbo, 3.0, header_y - 1.0),
            (prefix + "C", f"Cable {cable_number:02d} 144FO", 0.0, header_y - 2.0),
        ])
    annotations = [
        make_text(handle, "TABLE", text, x, y, block_attrs=role)
        for handle, text, x, y in values
    ]

    tables = _table_records(annotations)

    assert len(tables) == 2
    assert [
        [row.get("SLIMBOX") for row in table["rows"] if row.get("SLIMBOX")]
        for table in tables
    ] == [["PBO242"], ["PBO142"]]


def test_main_cable_uses_distribution_origin_when_repeated_label_number_differs(make_text):
    main = feature("CABLE", "MAIN6", LineString([(0, 0), (1, 0)]), {
        "CODE": "CDI-NET-0001", "CAPACITE": 144,
        "EXTREMITE": "BPE-NET-06",
    })
    distribution = feature("CABLE", "D6", LineString([(1, 0), (2, 0)]), {
        "CODE": "CDI-NET-0002", "CAPACITE": 48,
        "ORIGINE": "BPE-NET-06", "EXTREMITE": "PBO-NET-361",
    })
    role = {"layout_role": "SCHEMATIC_ZONE"}
    values = [
        ("H1", "Port ODF", 0.0, 10.0),
        ("H2", "Distribution-1", 1.0, 10.0),
        ("H3", "Distribution-2", 2.0, 10.0),
        ("H4", "Slimbox", 3.0, 10.0),
        ("R1", "121-144 Cable 04 144FO", 0.0, 9.0),
        ("R2", "121-144", 1.0, 9.0),
        ("R3", "13-36", 2.0, 9.0),
        ("R4", "PBO361", 3.0, 9.0),
        # The drawing reuses Cable 04 on downstream schematic sections; it
        # is not the generated BPE number and therefore cannot be the join key.
        ("C0", "Cable 04 144FO", 0.0, 8.0),
    ]
    annotations = [
        make_text(handle, "TABLE", text, x, y, block_attrs=role)
        for handle, text, x, y in values
    ]

    result = apply_schematic_fibre_fields(annotations, [main, distribution])

    assert result["applied"] == 2
    assert main.fixed_props["NB_FIBRE_UTIL"] == 144
    assert distribution.fixed_props["NB_FIBRE_UTIL"] == 36


def test_schematic_table_capacity_is_dynamic_and_ambiguous_matches_stay_empty(make_text):
    first = feature("CABLE", "C1", LineString([(0, 0), (1, 0)]), {
        "CODE": "CDI-NET-0001", "CAPACITE": 96, "EXTREMITE": "BPE-NET-02",
    })
    duplicate = feature("CABLE", "C2", LineString([(0, 1), (1, 1)]), {
        "CODE": "CDI-NET-0002", "CAPACITE": 96, "EXTREMITE": "BPE-ALT-02",
    })
    role = {"layout_role": "SCHEMATIC"}
    annotations = [
        make_text("H1", "TABLE", "Port ODF", 0, 10, block_attrs=role),
        make_text("H2", "TABLE", "Distribution-1", 1, 10, block_attrs=role),
        make_text("H3", "TABLE", "Distribution-2", 2, 10, block_attrs=role),
        make_text("H4", "TABLE", "Slimbox", 3, 10, block_attrs=role),
        make_text("C0", "TABLE", "Cable 02 96FO", -1, 8, block_attrs=role),
        make_text("R1", "TABLE", "1-48", 0, 9, block_attrs=role),
        make_text("R2", "TABLE", "1-48", 1, 9, block_attrs=role),
        make_text("R4", "TABLE", "PB0002", 3, 9, block_attrs=role),
        make_text("R5", "TABLE", "49-96", 0, 8, block_attrs=role),
        make_text("R6", "TABLE", "49-96", 1, 8, block_attrs=role),
        make_text("R8", "TABLE", "Stump", 3, 8, block_attrs=role),
    ]

    result = apply_schematic_fibre_fields(annotations, [first, duplicate])

    assert result["applied"] == 0
    assert result["unresolved"][0]["reason"] == "AMBIGUOUS_MAIN_CABLE_MATCH"
    assert "NB_FIBRE_UTIL" not in first.fixed_props
    assert "NB_FIBRE_UTIL" not in duplicate.fixed_props
