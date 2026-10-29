"""Source evidence must constrain coordinate guesses without inventing a CRS."""
import importlib.util

import ezdxf
import pytest


def diagnose(doc):
    assert importlib.util.find_spec('cad2gis.coordinate_diagnostics') is not None
    from cad2gis.coordinate_diagnostics import diagnose_coordinate_evidence
    return diagnose_coordinate_evidence(doc)


def text(space, value, point=(0, 0), layer='notes', height=1):
    return space.add_text(value, dxfattribs={'insert': point, 'layer': layer, 'height': height})


def test_explicit_independent_crs_is_bound_to_used_layout_and_handle():
    doc = ezdxf.new()
    note = text(doc.layout(), '2.高程为1956年黄海高程系；坐标系为独立坐标系。')
    text(doc.layout(), '图中尺寸除管径以mm计外其余均以m计。', (0, -2))
    result = diagnose(doc)
    assert result['status'] == 'SOURCE_DECLARED_LOCAL'
    assert result['declared_local_crs'][0]['source_ref']['handle'] == note.dxf.handle
    assert result['declared_local_crs'][0]['source_ref']['layout'] == doc.layout().name
    assert result['unit_evidence'][0]['linear_unit'] == 'm'
    assert result['unit_evidence'][0]['exceptions'] == ['pipe_diameter:mm']
    assert result['registration_mode'] == 'CONTROL_POINT_REGISTRATION'
    assert result['automatic_georeference_allowed'] is False


def test_unused_blocks_legend_examples_and_negated_declarations_do_not_confirm_local():
    doc = ezdxf.new()
    text(doc.blocks.new('UNUSED'), '坐标系为独立坐标系。')
    text(doc.modelspace(), '坐标系为独立坐标系。', layer='图例')
    text(doc.modelspace(), '本图不采用独立坐标系。')
    assert not diagnose(doc)['declared_local_crs']


def test_referenced_titleblock_keeps_occurrence_and_world_position():
    doc = ezdxf.new()
    block = doc.blocks.new('TITLEBLOCK')
    note = text(block, '本图采用独立坐标系。', (5, 8))
    insert = doc.modelspace().add_blockref('TITLEBLOCK', (100, 200))
    row = diagnose(doc)['declared_local_crs'][0]
    assert row['source_ref']['insert_chain'] == [insert.dxf.handle]
    assert row['source_ref']['handle'] == note.dxf.handle
    assert row['point'] == pytest.approx([105, 208])


def test_multiple_frame_declarations_do_not_pick_one_global_crs():
    doc = ezdxf.new()
    text(doc.layout(), '本图采用独立坐标系。')
    text(doc.layouts.new('other'), '坐标系：CGCS2000，EPSG:4547')
    result = diagnose(doc)
    assert result['status'] == 'CONFLICTING_SOURCE_DECLARATIONS'
    assert result['registration_mode'] == 'SCOPE_DRAWING_REGIONS_FIRST'
    assert result['declared_external_crs'][0]['epsg_candidates'] == [4547]


def test_xy_labels_match_leader_endpoints_without_swapping_cad_geometry():
    doc = ezdxf.new()
    for i in range(3):
        x, y = 72000 + 50*i, -19000 + 70*i
        text(doc.modelspace(), f'Y={x:.2f}', (x-10, y+4), '通信坐标标注')
        text(doc.modelspace(), f'X={y:.2f}', (x-10, y+2), '通信坐标标注')
        doc.modelspace().add_line((x, y), (x-8, y+3), dxfattribs={'layer':'通信坐标标注'})
    result = diagnose(doc)['survey_axis_evidence']
    assert result['status'] == 'SOURCE_LABEL_MAPPING_CONFIRMED'
    assert result['cad_x_label'] == 'Y' and result['cad_y_label'] == 'X'
    assert result['swap_geometry'] is False and result['pair_count'] == 3
    assert result['pairs'][0]['leader_source_ref']['handle']


def schematic(values=(10, 12, 14, 16), total=52, repeated=True, ambiguous=False):
    doc = ezdxf.new()
    text(doc.modelspace(), f'本工程布放24芯光缆{total}米', (0,-20))
    for i,value in enumerate(values):
        x=i*20
        length=10 if repeated else value
        doc.modelspace().add_lwpolyline([(x,0),(x+length,0)],dxfattribs={'layer':'新建光缆'})
        text(doc.modelspace(), str(value), (x+length/2,1), '光缆数字')
        if ambiguous:
            text(doc.modelspace(), str(value+1), (x+length/2,-1), '光缆数字')
    return doc


def test_equal_parallel_spans_with_different_lengths_and_total_closure_are_schematic():
    result = diagnose(schematic())
    assert result['status'] == 'SCHEMATIC_LENGTH_CONFLICT'
    assert result['registration_mode'] == 'SURVEYED_ASSET_AND_ROUTE_RECONSTRUCTION'
    group = result['schematic_length_evidence'][0]
    assert group['matched_span_count'] == 4
    assert group['annotation_sum_m'] == 52
    assert group['source_total_m'] == 52
    assert len(group['pairs']) == 4
    assert group['single_affine_matches_annotated_lengths'] is False


@pytest.mark.parametrize('kwargs', [
    {'total':100}, {'repeated':False}, {'ambiguous':True},
    {'values':(10,10,10,10),'total':40},
    {'values':(10,12,14),'total':36},
    {'values':(10,10.1,10.2,10.3),'total':40.6},
])
def test_numbers_geometry_or_an_unmatched_total_alone_are_not_schematic_proof(kwargs):
    assert not diagnose(schematic(**kwargs))['schematic_length_evidence']


def test_legend_only_repeated_spans_do_not_classify_physical_geometry():
    doc=schematic()
    for entity in doc.modelspace():
        entity.dxf.layer='图例'
    assert not diagnose(doc)['schematic_length_evidence']


def test_source_coordinates_are_not_modified():
    doc=schematic()
    lines=list(doc.modelspace().query('LWPOLYLINE'))
    original=[list(e.get_points()) for e in lines]
    diagnose(doc)
    assert [list(e.get_points()) for e in lines] == original


def test_measured_length_variation_is_detected_even_below_ten_percent():
    result=diagnose(schematic(values=(52,53,54,55,56), total=270))
    assert result['status']=='SCHEMATIC_LENGTH_CONFLICT'


def test_distinct_external_epsg_declarations_require_region_scoping():
    doc=ezdxf.new()
    text(doc.layout(),'坐标系：EPSG:4547')
    text(doc.layouts.new('other'),'坐标系：EPSG:4548')
    assert diagnose(doc)['status']=='CONFLICTING_SOURCE_DECLARATIONS'


def test_schematic_diagnostic_is_scoped_and_does_not_reject_every_drawing_geometry():
    doc=schematic()
    doc.modelspace().add_line((500000,3000000),(500100,3000100),dxfattribs={'layer':'survey'})
    result=diagnose(doc)
    assert result['drawing_wide_metric_rejection'] is False
    group=result['schematic_length_evidence'][0]
    assert group['scope']['kind']=='SOURCE_SEGMENT_SET'
    assert group['scope']['bounds'][2]<100
