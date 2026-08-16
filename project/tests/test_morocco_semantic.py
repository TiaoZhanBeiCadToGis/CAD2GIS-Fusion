# -*- coding: utf-8 -*-
"""Morocco profile regressions: ODF evidence, cable direction and relations."""

from shapely.geometry import LineString, Point, Polygon

from cad2gis.annotation_processor import link_semantic_annotations_to_primitives
from cad2gis.models import CADPrimitive
from cad2gis.semantic_mapper import SemanticMapper


def test_odf_label_prefers_small_device_polygon(app_config):
    outer = CADPrimitive(
        handle="outer", entity_type="HATCH", layer="0",
        geometry=Polygon([(-10, -10), (10, -10), (10, 10), (-10, 10)]),
    )
    odf = CADPrimitive(
        handle="odf", entity_type="HATCH", layer="0",
        geometry=Polygon([(-1, -1), (1, -1), (1, 1), (-1, 1)]),
    )
    label = CADPrimitive(
        handle="text", entity_type="TEXT", layer="0",
        geometry=Point(0, 0), text_content="ODF01",
    )
    patterns = app_config.rules["semantic_annotation_patterns"]

    assert link_semantic_annotations_to_primitives(
        [label], [outer, odf], patterns, max_distance=5
    ) == 1
    assert odf.attributes["_semantic_text"] == ["ODF01"]
    assert "_semantic_text" not in outer.attributes


def test_fibre_count_does_not_invent_network_role(app_config):
    mapper = SemanticMapper(app_config)
    upstream = CADPrimitive(
        handle="u", entity_type="LINE", layer="MICRO CABLE 144FO",
        geometry=LineString([(0, 0), (1, 0)]),
    )
    downstream = CADPrimitive(
        handle="d", entity_type="LINE", layer="MICRO CABLE 48FO",
        geometry=LineString([(0, 0), (1, 0)]),
    )

    up = mapper.map_one(upstream)
    down = mapper.map_one(downstream)

    assert up.attributes["CAPACITE"] == 144
    assert up.attributes["CAPACITY_SOURCE"] == "CAD_LAYER"
    assert down.attributes["CAPACITE"] == 48
    assert down.attributes["CAPACITY_SOURCE"] == "CAD_LAYER"
    assert "CABLE_DIRECTION" not in up.attributes
    assert "TYPE_CABLE" not in up.attributes
    assert "CABLE_DIRECTION" not in down.attributes
    assert "TYPE_CABLE" not in down.attributes


def test_odf_annotation_adds_id_and_capacity(app_config):
    mapper = SemanticMapper(app_config)
    odf = CADPrimitive(
        handle="odf", entity_type="HATCH", layer="0",
        geometry=Polygon([(0, 0), (10, 0), (10, 5), (0, 5)]),
        attributes={"_semantic_text": ["ODF01", "144FO"]},
    )

    result = mapper.map_one(odf)

    assert result.standard_code == "4303013"
    assert result.review_required is False
    assert result.attributes["ODF_ID"] == "ODF01"
    assert result.attributes["CAPACITE"] == 144


def test_internal_odf_line_is_a_relation_not_a_cable(app_config):
    mapper = SemanticMapper(app_config)
    line = CADPrimitive(
        handle="rel", entity_type="LINE", layer="0",
        geometry=LineString([(0, 0), (10, 0)]),
        block_attrs={
            "layout_role": "INTERNAL_SCHEMATIC",
            "relation_target_handle": "odf",
        },
    )

    result = mapper.map_one(line)

    assert result.standard_code == "AUX_FDT_ODF"
    assert result.attributes["DATA_ROLE"] == "RELATION"
    assert result.attributes["RELATION_TYPE"] == "FDT_ODF"
    assert "CABLE_DIRECTION" not in result.attributes
    assert "CAPACITE" not in result.attributes

