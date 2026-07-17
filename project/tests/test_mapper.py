from cad2gis.contracts import CADPrimitive, SourceRef
from cad2gis.domain.ftth import FTTHMapper, FTTHProfile

from conftest import profile_dir


def test_exact_layer_and_nearby_text_map_to_box() -> None:
    primitive = CADPrimitive(
        SourceRef("sample.dxf", None, "10"), "INSERT", "BOITE", {"type": "Point", "coordinates": [1, 2]},
        block_name="PBO", text_refs=["PBO-001", "16芯", "PM-01"],
    )
    candidate = FTTHMapper(FTTHProfile.load(profile_dir())).map_one(primitive)
    assert candidate is not None
    assert candidate.target_layer == "BOITE"
    assert candidate.attributes["CODE"] == "PBO-001"
    assert candidate.attributes["CAPACITE"] == 16
    assert candidate.attributes["REF_PM"] == "PM-01"


def test_committee_legend_terms_map_to_business_subtypes() -> None:
    mapper = FTTHMapper(FTTHProfile.load(profile_dir()))
    cases = [
        ("Fiber Distribution Terminal FDT-72 72F", "BOITE", "FDT"),
        ("ONT-MDU-01 building optical network terminal", "BOITE", "ONT_MDU"),
        ("HUB optical line terminal OLT-01", "SITE", "OLT"),
        ("New Pole 7 m", "PTECH", "POLE"),
        ("Feeder cable 144F aerial", "CABLE", "FEEDER"),
        ("Underground duct route", "INFRASTRUCTURE", "UNDERGROUND_ROUTE"),
    ]
    for index, (label, target, subtype) in enumerate(cases):
        geometry = {"type": "LineString", "coordinates": [[0, 0], [1, 0]]}
        if target in {"BOITE", "SITE", "PTECH"}:
            geometry = {"type": "Point", "coordinates": [index, 0]}
        primitive = CADPrimitive(
            SourceRef("sample.dxf", None, str(index)),
            "INSERT" if geometry["type"] == "Point" else "LINE",
            "0",
            geometry,
            text_refs=[label],
        )
        candidate = mapper.map_one(primitive)
        assert candidate is not None
        assert candidate.target_layer == target
        type_field = "TYPE_CABLE" if target == "CABLE" else "TYPE"
        assert candidate.attributes[type_field] == subtype


def test_layout_blocks_are_filtered_before_semantic_mapping() -> None:
    primitive = CADPrimitive(
        SourceRef("sample.dxf", None, "20"),
        "INSERT",
        "TITLE_BLOCK",
        {"type": "Point", "coordinates": [0, 0]},
        block_name="LEGEND_CABLE",
    )
    candidate = FTTHMapper(FTTHProfile.load(profile_dir())).map_one(primitive)
    assert candidate is None
