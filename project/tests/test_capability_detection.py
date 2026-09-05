from __future__ import annotations

from shapely.geometry import LineString, Point, Polygon

from cad2gis.capability_detection import (
    detect_delivery_capabilities,
    detect_source_capabilities,
)
from cad2gis.capability_model import (
    CapabilityFinding,
    CapabilityName,
    CapabilityPhase,
    CapabilityReport,
    CapabilityStatus,
)
from cad2gis.models import CADPrimitive, GISFeature


def _primitive(handle, layer, geometry, *, text=None, block=None, instance_code=None):
    return CADPrimitive(
        handle=handle,
        entity_type="TEXT" if text is not None else "INSERT" if block else "LWPOLYLINE",
        layer=layer,
        geometry=geometry,
        text_content=text,
        block_name=block,
        instance_code=instance_code,
    )


def _settings():
    return {
        "capabilities": {
            "homepass_area_service": {
                "mode": "auto",
                "authorized": True,
                "annotation_layers": ["Home Number"],
                "area_layers": ["FAT AREA"],
                "service_device_layers": ["FAT DEVICE"],
                "service_device_patterns": ["FAT"],
                "area_device_tolerance": 0.01,
            },
            "carrier_network": {
                "mode": "auto",
                "authorized": True,
                "source_layers": ["SLING WIRE"],
            },
        }
    }


def test_homepass_capability_requires_labels_areas_and_unique_fats():
    annotations = [
        _primitive("H1", "Home Number", Point(2, 2), text="101"),
    ]
    primitives = [
        _primitive(
            "A1",
            "FAT AREA",
            Polygon([(0, 0), (5, 0), (5, 5), (0, 5)]),
        ),
        _primitive("F1", "FAT DEVICE", Point(4, 4), block="FAT"),
    ]

    report = detect_source_capabilities(primitives, annotations, _settings())
    finding = report.require(CapabilityName.HOMEPASS_AREA_SERVICE)

    assert finding.status is CapabilityStatus.AVAILABLE
    assert set(finding.evidence_refs) == {"TEXT:H1", "AREA:A1", "BOITE:F1"}


def test_homepass_capability_is_conflicting_when_an_area_has_two_candidate_fats():
    annotations = [
        _primitive("H1", "Home Number", Point(2, 2), text="101"),
    ]
    primitives = [
        _primitive(
            "A1",
            "FAT AREA",
            Polygon([(0, 0), (5, 0), (5, 5), (0, 5)]),
        ),
        _primitive("F1", "FAT DEVICE", Point(3, 3), block="FAT"),
        _primitive("F2", "FAT DEVICE", Point(4, 4), block="FAT"),
    ]

    finding = detect_source_capabilities(
        primitives, annotations, _settings()
    ).require(CapabilityName.HOMEPASS_AREA_SERVICE)

    assert finding.status is CapabilityStatus.CONFLICTING
    assert "AREA_WITH_MULTIPLE_SERVICE_DEVICES" in finding.reason_codes
    assert {"BOITE:F1", "BOITE:F2"} <= set(finding.evidence_refs)


def test_authorized_open_area_representation_enables_resolver_capability():
    settings = _settings()
    settings["capabilities"]["homepass_area_service"][
        "allow_ordered_open_area_closure"
    ] = True
    annotations = [
        _primitive("H1", "Home Number", Point(2, 2), text="101"),
    ]
    primitives = [
        _primitive(
            "A1", "FAT AREA",
            LineString([(0, 0), (5, 0), (5, 5), (0, 5)]),
        ),
        _primitive("F1", "FAT DEVICE", Point(4, 4), block="FAT"),
    ]

    finding = detect_source_capabilities(
        primitives, annotations, settings
    ).require(CapabilityName.HOMEPASS_AREA_SERVICE)

    assert finding.status is CapabilityStatus.AVAILABLE


def test_unknown_layer_does_not_become_business_capability():
    unknown_line = _primitive(
        "L1", "MYSTERY", LineString([(0, 0), (1, 1)])
    )

    report = detect_source_capabilities([unknown_line], [], _settings())

    assert report.require(CapabilityName.CARRIER_NETWORK).status is CapabilityStatus.ABSENT


def test_profile_name_is_not_detector_evidence():
    settings = _settings()
    settings["semantic_profile_source"] = "gorontalo_dmph.yaml"

    finding = detect_source_capabilities([], [], settings).require(
        CapabilityName.HOMEPASS_AREA_SERVICE
    )

    assert finding.status in {CapabilityStatus.PARTIAL, CapabilityStatus.ABSENT}
    assert finding.status is not CapabilityStatus.AVAILABLE


def test_terminal_service_can_use_text_pattern_without_country_layer_name():
    settings = {
        "capabilities": {
            "terminal_building_service": {
                "mode": "auto",
                "authorized": True,
                "annotation_patterns": [r"^Imm\s+\d+$"],
                "boundary_layers": ["BUILDING OUTLINE"],
                "service_device_patterns": [r"PBO-\d+"],
            }
        }
    }
    annotations = [
        _primitive("I1", "TEXT_MISC", Point(2, 2), text="Imm 01"),
    ]
    primitives = [
        _primitive(
            "B1",
            "BUILDING OUTLINE",
            Polygon([(0, 0), (5, 0), (5, 5), (0, 5)]),
        ),
        _primitive("P1", "DEVICE", Point(4, 4), block="PBO-101"),
    ]

    finding = detect_source_capabilities(
        primitives, annotations, settings
    ).require(CapabilityName.TERMINAL_BUILDING_SERVICE)

    assert finding.status is CapabilityStatus.AVAILABLE


def test_service_device_pattern_can_match_instance_code_or_source_layer():
    settings = {
        "capabilities": {
            "terminal_building_service": {
                "mode": "auto",
                "authorized": True,
                "annotation_patterns": [r"^Imm\s+\d+$"],
                "boundary_layers": ["BUILDING OUTLINE"],
                "service_device_patterns": [r"PBO[-.]\d+"],
                "service_device_pattern_fields": ["instance_code", "layer"],
                "defer_relation_uniqueness_to_resolver": True,
            }
        }
    }
    annotations = [_primitive("I1", "TEXT", Point(2, 2), text="Imm 01")]
    primitives = [
        _primitive(
            "B1",
            "BUILDING OUTLINE",
            LineString([(0, 0), (5, 0), (5, 5)]),
        ),
        _primitive(
            "P1", "PBO-DEVICE-ANNOTATION", Point(4, 4),
            instance_code="PBO-101",
        ),
    ]

    finding = detect_source_capabilities(
        primitives, annotations, settings
    ).require(CapabilityName.TERMINAL_BUILDING_SERVICE)

    assert finding.status is CapabilityStatus.AVAILABLE
    assert "BOITE:P1" in finding.evidence_refs


def test_device_pattern_fields_prevent_network_identifiers_from_becoming_devices():
    settings = {
        "capabilities": {
            "homepass_area_service": {
                "authorized": True,
                "annotation_layers": ["HOME"],
                "area_layers": ["AREA"],
                "service_device_patterns": [r"FAT", r"DMPH[-.]\d"],
            }
        }
    }
    annotations = [_primitive("H1", "HOME", Point(2, 2), text="1")]
    primitives = [
        _primitive("A1", "AREA", Polygon([(0, 0), (5, 0), (5, 5), (0, 5)])),
        _primitive("F1", "DEVICE", Point(4, 4), block="FAT"),
        _primitive("P1", "POLE", Point(3, 3), instance_code="DMPH-1.P001"),
    ]

    finding = detect_source_capabilities(
        primitives, annotations, settings
    ).require(CapabilityName.HOMEPASS_AREA_SERVICE)

    assert finding.status is CapabilityStatus.AVAILABLE
    assert "BOITE:F1" in finding.evidence_refs
    assert "BOITE:P1" not in finding.evidence_refs


def test_delivery_detection_confirms_rooted_network_from_formal_endpoints():
    settings = {
        "capabilities": {
            "rooted_optical_network": {"mode": "auto", "authorized": True},
        }
    }
    source = detect_source_capabilities([], [], settings)
    features = [
        GISFeature(
            handle="S1", feature_type="SITE", standard_code="4102011",
            geometry=Point(0, 0), fixed_props={"CODE": "FDT-01"},
        ),
        GISFeature(
            handle="C1", feature_type="CABLE", standard_code="4203011",
            geometry=LineString([(0, 0), (1, 1)]),
            fixed_props={"ORIGINE": "FDT-01", "EXTREMITE": "PBO-01"},
        ),
    ]

    finding = detect_delivery_capabilities(features, source, settings).require(
        CapabilityName.ROOTED_OPTICAL_NETWORK
    )

    assert finding.status is CapabilityStatus.AVAILABLE
    assert set(finding.evidence_refs) == {"SITE:S1", "CABLE:C1"}


def test_support_colocation_can_be_confirmed_by_root_cable_contact():
    settings = {
        "capabilities": {
            "support_colocation": {
                "mode": "auto",
                "authorized": True,
                "delivery_relation_types": ["site_cable_endpoint"],
                "tolerance": 0.01,
            },
        }
    }
    source = detect_source_capabilities([], [], settings)
    features = [
        GISFeature(
            handle="S1", feature_type="SITE", standard_code="4102011",
            geometry=Point(0, 0), fixed_props={"CODE": "FDT-01"},
        ),
        GISFeature(
            handle="C1", feature_type="CABLE", standard_code="4203011",
            geometry=LineString([(0, 0), (1, 1)]),
            fixed_props={"ORIGINE": "FDT-01", "EXTREMITE": "PBO-01"},
        ),
    ]

    finding = detect_delivery_capabilities(features, source, settings).require(
        CapabilityName.SUPPORT_COLOCATION
    )

    assert finding.status is CapabilityStatus.AVAILABLE
    assert finding.evidence_refs == ("COLOCATION:S1:C1",)


def test_capability_settings_are_immutable_and_reports_merge_by_phase():
    source = CapabilityReport((CapabilityFinding(
        name=CapabilityName.ROOTED_OPTICAL_NETWORK,
        phase=CapabilityPhase.SOURCE,
        status=CapabilityStatus.PARTIAL,
        reason_codes=("ROOT_LABEL_ONLY",),
        evidence_refs=("TEXT:R1",),
        settings={"snap": 0.1},
    ),))
    delivery = CapabilityReport((CapabilityFinding(
        name=CapabilityName.ROOTED_OPTICAL_NETWORK,
        phase=CapabilityPhase.DELIVERY,
        status=CapabilityStatus.AVAILABLE,
        reason_codes=("ROOT_AND_EDGES",),
        evidence_refs=("SITE:S1", "CABLE:C1"),
        settings={"snap": 0.1},
    ),))

    merged = source.merged_with(delivery).require(
        CapabilityName.ROOTED_OPTICAL_NETWORK
    )

    assert merged.phase is CapabilityPhase.DELIVERY
    assert merged.status is CapabilityStatus.AVAILABLE
    assert set(merged.evidence_refs) == {"TEXT:R1", "SITE:S1", "CABLE:C1"}
    try:
        merged.settings["snap"] = 5
    except TypeError:
        pass
    else:
        raise AssertionError("Capability settings must be immutable")


def test_partial_delivery_observation_does_not_erase_complete_source_capability():
    source = CapabilityReport((_finding := CapabilityFinding(
        name=CapabilityName.ROOTED_OPTICAL_NETWORK,
        phase=CapabilityPhase.SOURCE,
        status=CapabilityStatus.AVAILABLE,
        reason_codes=("COMPLETE_SOURCE_GRAPH",),
        evidence_refs=("TEXT:R1", "PRIMITIVE:C1"),
        settings={"authorized": True},
    ),))
    delivery = CapabilityReport((CapabilityFinding(
        name=CapabilityName.ROOTED_OPTICAL_NETWORK,
        phase=CapabilityPhase.DELIVERY,
        status=CapabilityStatus.PARTIAL,
        reason_codes=("CODES_NOT_ASSIGNED_YET",),
        evidence_refs=("SITE:S1",),
        settings={"authorized": True},
    ),))

    merged = source.merged_with(delivery).require(
        CapabilityName.ROOTED_OPTICAL_NETWORK
    )

    assert merged.status is CapabilityStatus.AVAILABLE
