from shapely.geometry import Point

from cad2gis.models import GISFeature
from cad2gis.multidimensional_classifier import classify_boites


def _feature(layer: str, code: str, geometry=None, **props) -> GISFeature:
    return GISFeature(
        handle=f"H-{code}",
        feature_type=layer,
        standard_code="4103011" if layer == "BOITE" else "4101011",
        layer=layer, geometry=geometry,
        fixed_props={"CODE": code, **props},
    )


def _contract() -> dict:
    return {
        "version": "TEST-1",
        "layers": {
            "BOITE": {
                "formal_domains": {
                    "TYPE": ["PBO", "BPE"],
                    "MODE_POSE": ["IMMEUBLE", "CHAMBRE"],
                },
                "mixed_value_aliases": {
                    "PBO_IMMEUBLE": {"TYPE": "PBO", "MODE_POSE": "IMMEUBLE"},
                },
                "verified_semantic_statuses": ["HUMAN_VERIFIED"],
                "service_access_evidence": ["BUILDING_FACE_LAST_BOITE"],
                "coincident_imb_service_confirmation": {
                    "enabled": True,
                    "maximum_distance": 0.0,
                    "verification_source": "PROJECT_OWNER_CONFIRMATION_20260830",
                },
            }
        },
    }


def test_confirmed_colocated_imb_service_relation_sets_pbo_immeuble_fields():
    boite = _feature("BOITE", "PBO-1", Point(1, 2), TYPE="PBO")
    imb = _feature(
        "IMB", "IMM-1", Point(1, 2), BPE_CODE="PBO-1",
        ACCESS_EVIDENCE="BUILDING_FACE_LAST_BOITE",
        SEMANTIC_STATUS="DERIVED_CANDIDATE",
    )

    report = classify_boites([boite, imb], _contract())

    assert report["confirmed_colocated_building_access_boxes"] == 1
    assert boite.fixed_props["FUNCTION_ROLE"] == "BUILDING_ACCESS_BOX"
    assert boite.fixed_props["MODE_POSE"] == "IMMEUBLE"
    assert boite.fixed_props["MODE_POSE_SOURCE"] == (
        "PROJECT_OWNER_CONFIRMATION_20260830"
    )


def test_non_colocated_imb_service_relation_does_not_set_installation_mode():
    boite = _feature("BOITE", "PBO-1", Point(1, 2), TYPE="PBO")
    imb = _feature(
        "IMB", "IMM-1", Point(1.1, 2), BPE_CODE="PBO-1",
        ACCESS_EVIDENCE="BUILDING_FACE_LAST_BOITE",
    )

    classify_boites([boite, imb], _contract())

    assert "MODE_POSE" not in boite.fixed_props


def test_explicit_source_composite_boite_type_keeps_installation_mode():
    boite = _feature("BOITE", "PBO-2", TYPE="PBO_IMMEUBLE")

    classify_boites([boite], _contract())

    assert boite.fixed_props["TYPE"] == "PBO"
    assert boite.fixed_props["MODE_POSE"] == "IMMEUBLE"
