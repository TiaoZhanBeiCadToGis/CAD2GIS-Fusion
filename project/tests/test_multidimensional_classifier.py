from cad2gis.models import GISFeature
from cad2gis.multidimensional_classifier import classify_boites


def _feature(layer: str, code: str, **props) -> GISFeature:
    return GISFeature(
        handle=f"H-{code}",
        feature_type=layer,
        standard_code="4103011" if layer == "BOITE" else "4101011",
        layer=layer,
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
            }
        },
    }


def test_imb_service_relation_does_not_invent_boite_installation_mode():
    boite = _feature("BOITE", "PBO-1", TYPE="PBO")
    imb = _feature(
        "IMB", "IMM-1", BPE_CODE="PBO-1",
        ACCESS_EVIDENCE="BUILDING_FACE_LAST_BOITE",
        SEMANTIC_STATUS="HUMAN_VERIFIED",
    )

    report = classify_boites([boite, imb], _contract())

    assert report["verified_building_access_boxes"] == 1
    assert boite.fixed_props["FUNCTION_ROLE"] == "BUILDING_ACCESS_BOX"
    assert "MODE_POSE" not in boite.fixed_props
    assert "MODE_POSE_CANDIDATE" not in boite.fixed_props
    assert boite.fixed_props["MODE_POSE_NULL_REASON"] == (
        "NO_EXPLICIT_SOURCE_INSTALLATION_EVIDENCE"
    )


def test_explicit_source_composite_boite_type_keeps_installation_mode():
    boite = _feature("BOITE", "PBO-2", TYPE="PBO_IMMEUBLE")

    classify_boites([boite], _contract())

    assert boite.fixed_props["TYPE"] == "PBO"
    assert boite.fixed_props["MODE_POSE"] == "IMMEUBLE"
