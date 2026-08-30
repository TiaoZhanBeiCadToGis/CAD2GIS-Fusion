# -*- coding: utf-8 -*-
"""Named TOPOLOGY layouts supply membership, never GIS coordinates."""

from shapely.geometry import LineString, Point

from cad2gis.models import CADPrimitive
from cad2gis.topology_layout import build_topology_layout_framework


def _line(handle, layout, y):
    return CADPrimitive(
        handle=handle,
        entity_type="LINE",
        layer="CABLE ADSS 48C/4T",
        geometry=LineString([(0, y), (10, y)]),
        block_attrs={"paper_layouts": [layout]},
    )


def _device(handle, layout, x, y):
    return CADPrimitive(
        handle=handle,
        entity_type="INSERT",
        layer="FAT",
        geometry=Point(x, y),
        block_attrs={"paper_layouts": [layout]},
    )


def test_two_topology_sheets_build_distinct_auditable_frameworks():
    left = _line("L01", "FDT-01 TOPOLOGY", 0)
    right = _line("L02", "FDT-02 TOPOLOGY", 20)
    left_device = _device("D01", "FDT-01 TOPOLOGY", 5, 1)
    right_device = _device("D02", "FDT-02 TOPOLOGY", 5, 19)
    primitives = [left, right, left_device, right_device]

    stats = build_topology_layout_framework(primitives, device_join_distance=2)

    assert stats["layout_count"] == 2
    assert left.attributes["_topology_framework_ids"] != right.attributes["_topology_framework_ids"]
    assert left_device.attributes["_topology_framework_ids"] == left.attributes["_topology_framework_ids"]
    assert right_device.attributes["_topology_framework_ids"] == right.attributes["_topology_framework_ids"]
    assert left_device.geometry.equals(Point(5, 1))  # diagram stage does not move it
    assert left_device.attributes["_topology_framework_source_handles"] == ["L01"]


def test_equidistant_device_is_left_unassigned_instead_of_guessed():
    lower = _line("L10", "FDT-01 TOPOLOGY", 0)
    upper = _line("L11", "FDT-01 TOPOLOGY", 2)
    ambiguous = _device("D10", "FDT-01 TOPOLOGY", 5, 1)
    stats = build_topology_layout_framework(
        [lower, upper, ambiguous], line_join_tolerance=0.05, device_join_distance=2
    )
    assert stats["ambiguous_devices"] == 1
    assert "_topology_framework_ids" not in ambiguous.attributes


def test_layout_framework_collects_source_dmph_roots_per_topology_sheet():
    left = _line("L20", "FDT-01 TOPOLOGY", 0)
    right = _line("L21", "FDT-02 TOPOLOGY", 20)
    left_root = CADPrimitive(
        handle="T20", entity_type="TEXT", layer="ANNOTATION",
        geometry=Point(0, 0), text_content="DMPH-1.010",
        block_attrs={"paper_layouts": ["FDT-01 TOPOLOGY"]},
    )
    right_root = CADPrimitive(
        handle="T21", entity_type="TEXT", layer="ANNOTATION",
        geometry=Point(0, 20), text_content="DMPH-2.011",
        block_attrs={"paper_layouts": ["FDT-02 TOPOLOGY"]},
    )

    stats = build_topology_layout_framework([left, right, left_root, right_root])

    assert stats["layout_tree_roots"] == {
        "FDT-01 TOPOLOGY": ["DMPH-1.010"],
        "FDT-02 TOPOLOGY": ["DMPH-2.011"],
    }
    assert left_root.attributes["_topology_tree_roots"] == ["DMPH-1.010"]
