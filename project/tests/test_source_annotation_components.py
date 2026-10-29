import ezdxf
import pytest
from shapely.geometry import shape

from cad2gis.source_geometry import decode_source_geometry
from cad2gis.source_replay import build_index, entity_geometry


def test_dimension_recovers_existing_block_components_without_rendering_or_mutation():
    doc = ezdxf.new()
    dim = doc.modelspace().add_linear_dim(base=(0, 3), p1=(0, 0), p2=(10, 0))
    dim.render()
    entity = dim.dimension
    before = [(e.dxftype(), e.dxfattribs()) for e in entity.get_geometry_block()]
    geometry, detail = decode_source_geometry(entity, entity_geometry)
    assert geometry.geom_type == 'GeometryCollection'
    assert any(c['type'] == 'MTEXT' and c['text'] == '10' for c in detail['components'])
    assert any(c['type'] == 'LINE' for c in detail['components'])
    assert not detail.get('geometry_limitations')
    assert [(e.dxftype(), e.dxfattribs()) for e in entity.get_geometry_block()] == before


def test_dimension_without_native_block_does_not_regenerate_guessed_graphics():
    doc = ezdxf.new()
    entity = doc.modelspace().add_linear_dim(base=(0, 3), p1=(0, 0), p2=(10, 0)).dimension
    geometry, detail = decode_source_geometry(entity, entity_geometry)
    assert geometry is None
    assert detail['geometry_limitations'] == ['DIMENSION_NATIVE_BLOCK_MISSING_OR_EMPTY']


def test_unsupported_native_dimension_child_is_not_hidden_by_other_graphics():
    doc = ezdxf.new()
    dim = doc.modelspace().add_linear_dim(base=(0,3), p1=(0,0), p2=(10,0))
    dim.render()
    dim.dimension.get_geometry_block().add_ray((0,0), (1,0))
    geometry, detail = decode_source_geometry(dim.dimension, entity_geometry)
    assert geometry is not None
    assert any('RAY' in reason for reason in detail['geometry_limitations'])


def test_dimension_nested_transform_keeps_every_component_in_occurrence_wcs():
    doc = ezdxf.new()
    block = doc.blocks.new('DIM_BLOCK', base_point=(1, 1))
    dim = block.add_linear_dim(base=(0, 3), p1=(0, 0), p2=(10, 0))
    dim.render()
    doc.modelspace().add_blockref('DIM_BLOCK', (100, 200), dxfattribs={'rotation': 90, 'xscale': 2, 'yscale': 3})
    index = build_index(doc, source_sha256='a', dxf_sha256='b')
    record = next(r for r in index['records'] if r['type'] == 'DIMENSION')
    assert record['components']
    assert len(record['components']) == len(shape(record['geometry_wcs']).geoms)
    for component in record['components']:
        p = shape(component['geometry']).centroid
        expected = (100 - 3 * (p.y - 1), 200 + 2 * (p.x - 1))
        actual = shape(component['geometry_wcs']).centroid
        assert (actual.x, actual.y) == pytest.approx(expected)


def test_multileader_context_preserves_text_and_separate_leader_paths():
    from ezdxf.render.mleader import ConnectionSide
    from ezdxf.math import Vec2
    doc = ezdxf.new()
    builder = doc.modelspace().add_multileader_mtext()
    builder.set_content('Source label')
    builder.add_leader_line(ConnectionSide.left, [Vec2(0, 0), Vec2(2, 2)])
    builder.add_leader_line(ConnectionSide.left, [Vec2(0, 6), Vec2(2, 4)])
    builder.build(insert=Vec2(8, 3))
    geometry, detail = decode_source_geometry(builder.multileader, entity_geometry)
    assert geometry is not None
    assert 'Source label' in [c.get('text') for c in detail['components']]
    assert len(detail['leader_paths']) == 2
    assert not detail.get('geometry_limitations')


def test_source_delivery_exports_mixed_annotation_components_counts_parent_once(tmp_path):
    from cad2gis.source_cad_delivery import write_source_cad_delivery
    doc = ezdxf.new()
    dim = doc.modelspace().add_linear_dim(base=(0, 3), p1=(0, 0), p2=(10, 0))
    dim.render()
    index = build_index(doc, source_sha256='a', dxf_sha256='b')
    result = write_source_cad_delivery(tmp_path, index, [], [], [])
    assert result['source_record_count'] == result['exported_record_count'] == 1
    assert result['unsupported_record_count'] == 0
    assert sum(result['layers'].values()) > 1
    assert result['exported_feature_count'] == sum(result['layers'].values())
