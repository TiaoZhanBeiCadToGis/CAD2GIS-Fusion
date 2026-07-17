from cad2gis.contracts import CADPrimitive, SourceRef
from cad2gis.normalize import PreflightNormalizer
from cad2gis.settings import PreflightSettings


def test_exact_duplicates_are_removed_with_finding() -> None:
    primitive = CADPrimitive(SourceRef("a.dxf", None, "1"), "POINT", "BOITE", {"type": "Point", "coordinates": [0, 0]})
    duplicate = CADPrimitive(SourceRef("a.dxf", None, "2"), "POINT", "BOITE", {"type": "Point", "coordinates": [0, 0]})
    kept, findings = PreflightNormalizer(PreflightSettings()).run([primitive, duplicate])
    assert len(kept) == 1
    assert findings[0].rule_id == "exact_duplicate"
