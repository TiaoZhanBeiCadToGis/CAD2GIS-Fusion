from __future__ import annotations

from dataclasses import dataclass

from shapely.geometry import LineString, Point, Polygon

from cad2gis.models import CADPrimitive, GISFeature


@dataclass
class CapabilityFixture:
    primitives: list[CADPrimitive]
    annotations: list[CADPrimitive]
    features: list[GISFeature]
    config: dict
    service_settings: dict


def _primitive(handle, entity_type, layer, geometry, **kwargs):
    return CADPrimitive(
        handle=handle,
        entity_type=entity_type,
        layer=layer,
        geometry=geometry,
        source_file="anonymous.dxf",
        **kwargs,
    )


def _feature(handle, code, geometry, props):
    return GISFeature(
        handle=handle,
        feature_type="FORMAL",
        standard_code=code,
        geometry=geometry,
        layer="FORMAL",
        source_file="anonymous.dxf",
        confidence=1.0,
        category_type="thing",
        source_crs=3857,
        fixed_props=props,
    )


def hybrid_fixture() -> CapabilityFixture:
    building_edges = [
        _primitive("BL-1", "LINE", "BUILDING OUTLINE", LineString([(0, 0), (10, 0)])),
        _primitive("BL-2", "LINE", "BUILDING OUTLINE", LineString([(10, 0), (10, 10)])),
        _primitive("BL-3", "LINE", "BUILDING OUTLINE", LineString([(10, 10), (0, 10)])),
        _primitive("BL-4", "LINE", "BUILDING OUTLINE", LineString([(0, 10), (0, 0)])),
    ]
    primitives = [
        *building_edges,
        _primitive("PBO-SOURCE", "INSERT", "DEVICE", Point(8, 5), instance_code="PBO-1"),
        _primitive(
            "AREA-1", "HATCH", "SERVICE AREA",
            Polygon([(20, 0), (30, 0), (30, 10), (20, 10)]), is_closed=True,
        ),
        _primitive("FAT-SOURCE", "INSERT", "DEVICE", Point(25, 5), block_name="FAT"),
        _primitive("ROOT-EVIDENCE", "LINE", "OPTICAL NETWORK", LineString([(-5, 5), (25, 5)])),
        _primitive("SUPPORT-1", "POINT", "SUPPORT", Point(25, 5)),
        _primitive("UNKNOWN-1", "LINE", "MYSTERY", LineString([(100, 100), (101, 101)])),
    ]
    annotations = [
        _primitive("IMM-TEXT", "TEXT", "TEXT", Point(3, 7), text_content="Imm 01"),
        _primitive("HOME-TEXT", "TEXT", "HOME", Point(22, 2), text_content="101"),
    ]
    features = [
        _feature("ROOT", "4102011", Point(-5, 5), {"CODE": "FDT-1", "TYPE": "FDT"}),
        _feature("PBO-1", "4103011", Point(8, 5), {"CODE": "PBO-1", "TYPE": "PBO", "SOURCE_HANDLE": "PBO-SOURCE"}),
        _feature("FAT-1", "4103011", Point(25, 5), {"CODE": "FAT-1", "TYPE": "FAT", "SOURCE_HANDLE": "FAT-SOURCE"}),
        _feature("CAB-PBO", "4203011", LineString([(-5, 5), (8, 5)]), {"CODE": "CAB-PBO", "ORIGINE": "FDT-1", "EXTREMITE": "PBO-1"}),
        _feature("CAB-FAT", "4203011", LineString([(-5, 5), (25, 5)]), {"CODE": "CAB-FAT", "ORIGINE": "FDT-1", "EXTREMITE": "FAT-1"}),
    ]
    config = {
        "capabilities": {
            "terminal_building_service": {
                "authorized": True,
                "annotation_patterns": [r"^Imm\s+\d+$"],
                "boundary_layers": ["BUILDING OUTLINE"],
                "service_device_patterns": [r"PBO-\d+"],
                "service_device_pattern_fields": ["instance_code"],
                "defer_relation_uniqueness_to_resolver": True,
            },
            "homepass_area_service": {
                "authorized": True,
                "annotation_layers": ["HOME"],
                "area_layers": ["SERVICE AREA"],
                "service_device_patterns": [r"^FAT$"],
            },
            "rooted_optical_network": {
                "authorized": True,
                "source_layers": ["OPTICAL NETWORK"],
            },
            "support_colocation": {
                "authorized": True,
                "source_layers": ["SUPPORT"],
            },
        }
    }
    service_settings = {
        "service_resolution_strategy": "auto",
        "homepass_annotation_layers": ["HOME"],
        "homepass_area_layers": ["SERVICE AREA"],
        "homepass_service_boite_types": ["FAT"],
        "homepass_code_prefix": "SYN-BAT",
        "building_boundary_layers": ["BUILDING OUTLINE"],
        "building_service_boite_types": ["PBO"],
        "building_boundary_precision_grid": 0.0,
        "building_boite_route_tolerance": 0.01,
    }
    return CapabilityFixture(primitives, annotations, features, config, service_settings)
