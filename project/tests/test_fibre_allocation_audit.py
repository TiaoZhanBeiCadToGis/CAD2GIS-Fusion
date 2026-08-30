from shapely.geometry import LineString, Point

from cad2gis.fibre_allocation_audit import (
    audit_fibre_allocations,
    parse_fibre_range,
)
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
