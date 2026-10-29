import copy
import json
from pathlib import Path

import ezdxf
import geopandas as gpd
import pytest
from shapely.geometry import Point, LineString, shape
from cad2gis.models import CADPrimitive, GISFeature
from cad2gis.partition_evidence import partition_repeated_geometry
from cad2gis.asset_naming import assign_asset_names
from cad2gis.source_replay import build_index
from cad2gis.source_cad_delivery import write_source_cad_delivery
from cad2gis.explicit_telecom_vocabulary import bind_explicit_telecom_vocabulary


def p(handle, layer, geometry, text=None):
    return CADPrimitive(handle, 'TEXT' if text else 'INSERT' if geometry.geom_type=='Point' else 'LWPOLYLINE',
                        layer, geometry, text_content=text)


@pytest.mark.parametrize('scale', [.01, 1, 1000])
def test_translated_route_uses_segment_distance_and_independent_anchors(scale):
    items = [p('a','FO 24 CORE',LineString([(0,0),(100*scale,0),(100*scale,50*scale)])),
             p('b','FO 24 CORE',LineString([(0,200*scale),(100*scale,200*scale),(100*scale,250*scale)])),
             p('anchor','NEW POLE',Point(50*scale,0))]
    result=partition_repeated_geometry(items, [], source_sha256='a'*64)
    assert result['marked_handles']==['b']
    assert items[1].block_attrs['layout_role']=='SCHEMATIC_ZONE'
    assert result['translated_routes'][0]['anchor_handles']==[['anchor'],[]]


@pytest.mark.parametrize('both_anchored,reviewed', [(True,False),(False,True)])
def test_parallel_physical_routes_and_reviewed_policy_are_preserved(both_anchored,reviewed):
    items=[p('a','FO 24 CORE',LineString([(0,0),(100,0)])),p('b','FO 24 CORE',LineString([(0,200),(100,200)])),p('p','NEW POLE',Point(50,0))]
    if both_anchored:items.append(p('q','NEW POLE',Point(50,200)))
    assert not partition_repeated_geometry(items,[],source_sha256='a'*64,reviewed=reviewed)['marked_handles']


def test_catalogue_needs_heading_and_cannot_eat_crossing_network():
    items=[p(str(i),f'STYLE{i}',LineString([(0,i*2),(10,i*2)])) for i in range(4)]
    heading=[p('h','0',Point(0,10),'LEGENDA')]
    assert not partition_repeated_geometry(copy.deepcopy(items),[],source_sha256='a'*64)['marked_handles']
    assert len(partition_repeated_geometry(copy.deepcopy(items),heading,source_sha256='a'*64)['marked_handles'])==4
    items.append(p('live','FO 24 CORE',LineString([(-1,3),(11,3)])))
    assert not partition_repeated_geometry(items,heading,source_sha256='a'*64)['marked_handles']


def test_every_business_class_has_stable_name_without_fabricated_code():
    from cad2gis.network_postprocessor import BUSINESS_LAYER_BY_CODE
    codes = {layer:code for code,layer in BUSINESS_LAYER_BY_CODE.items()}
    features=[GISFeature('A1','test',code,geometry=Point(0,0),fixed_props={}) for code in codes.values()]
    first=assign_asset_names(features,source_sha256='1'*64,source_name='one.dwg')
    assert len(first['rules'])==8
    assert all(f.fixed_props['DISPLAY_LABEL'].endswith('-CAD-A1') and not f.fixed_props.get('CODE') for f in features)
    second=assign_asset_names(features[::-1],source_sha256='1'*64,source_name='renamed.dwg')
    assert {r['object_key'] for r in first['records']}=={r['object_key'] for r in second['records']}
    features[0].fixed_props['CODE']='real-source-17'
    third=assign_asset_names(features,source_sha256='1'*64,source_name='one.dwg')
    assert any(r['display_label']=='real-source-17' and r['label_source']=='FORMAL_CODE' for r in third['records'])


@pytest.mark.parametrize('source_handle,source_label,code', [
    ('10F2F', '1', 'IDN-GOR-BAT-000000001'),
    ('4BE', 'NN-1', ''),
    ('17096F', 'NN-287', ''),
])
def test_source_homepass_label_survives_final_asset_naming(source_handle, source_label, code):
    # Observed Hutabohu/Kletek/Lamteh source records: map names and formal
    # business identifiers serve different purposes, even when both exist.
    feature = GISFeature(
        f'IMB-HOMEPASS-{source_handle}', 'IMB', '4101011',
        geometry=Point(0, 0), fixed_props={
            'SOURCE_HANDLE': source_handle,
            'SOURCE_PREMISE_LABEL': source_label,
            'DISPLAY_LABEL': source_label,
            'LABEL_SOURCE': 'SOURCE_HOME_NUMBER_TEXT',
            'LABEL_CONFIDENCE': 0.99,
            'CODE': code,
        },
    )

    for _ in range(2):
        report = assign_asset_names([feature], source_sha256='1' * 64, source_name='source.dwg')
        assert feature.fixed_props['DISPLAY_LABEL'] == source_label
        assert feature.fixed_props['LABEL_SOURCE'] == 'SOURCE_HOME_NUMBER_TEXT'
        assert feature.fixed_props['CODE'] == code
        assert report['records'][0]['display_label'] == source_label
        assert report['records'][0]['code'] == (code or None)


def test_unconfirmed_display_text_cannot_override_formal_business_code():
    feature = GISFeature('A1', 'IMB', '4101011', geometry=Point(0, 0), fixed_props={
        'SOURCE_PREMISE_LABEL': '1',
        'DISPLAY_LABEL': 'unrelated text',
        'LABEL_SOURCE': 'SOURCE_HOME_NUMBER_TEXT',
        'CODE': 'FORMAL-1',
    })
    assign_asset_names([feature], source_sha256='1' * 64, source_name='source.dwg')
    assert feature.fixed_props['DISPLAY_LABEL'] == 'FORMAL-1'
    assert feature.fixed_props['LABEL_SOURCE'] == 'FORMAL_CODE'


def test_same_handle_in_two_drawings_has_different_global_identity():
    f=GISFeature('AB','test','4203011',geometry=LineString([(0,0),(1,1)]),fixed_props={})
    a=assign_asset_names([f],source_sha256='1'*64,source_name='x')['records'][0]['object_key']
    b=assign_asset_names([f],source_sha256='2'*64,source_name='x')['records'][0]['object_key']
    assert a!=b


def test_nested_insert_geometry_is_materialized_once_in_layout_coordinates(tmp_path):
    doc=ezdxf.new(); inner=doc.blocks.new('INNER',base_point=(1,1))
    line=inner.add_line((1,1),(3,1))
    outer=doc.blocks.new('OUTER'); outer.add_blockref('INNER',(10,0),dxfattribs={'rotation':90,'xscale':2,'yscale':3})
    doc.modelspace().add_blockref('OUTER',(100,200),dxfattribs={'rotation':90,'xscale':2,'yscale':2})
    doc.modelspace().add_ray((0,0),(1,0))
    index=build_index(doc,source_sha256='a'*64,dxf_sha256='b'*64)
    record=next(r for r in index['records'] if r['handle']==line.dxf.handle)
    assert shape(record['geometry_wcs']).equals_exact(LineString([(100,220),(92,220)]),1e-8)
    report=write_source_cad_delivery(tmp_path,index,[],[],[])
    assert report['accounted_record_count']==report['source_record_count']==4
    assert report['exported_record_count']==3 and report['unsupported_record_count']==1
    assert report['status']=='EXPORTED_WITH_UNSUPPORTED'
    frame=gpd.read_file(tmp_path/'source-cad.gpkg',layer='CAD_LINE')
    assert frame.crs is None
    assert frame.iloc[0].geometry.equals_exact(LineString([(100,220),(92,220)]),1e-8)


@pytest.mark.parametrize('layer,target', [('CMN_FIBRE_OPTIC','CABLE'),('新建光缆','CABLE'),('Communication_Ducts','INFRASTRUCTURE')])
def test_literal_source_terms_are_portable(layer,target):
    raw={};result=bind_explicit_telecom_vocabulary(raw,[p('a',layer,LineString([(0,0),(10,10)]))])
    assert result['rules'][0]['target_name']==target
    assert 'source_epsg' not in raw and 'capabilities' not in raw


@pytest.mark.parametrize('layer',['STL_STREETLIGHTS','TRF_SIGNALS','网络','ROAD','12芯标注','图例'])
def test_generic_or_electrical_layers_do_not_authorize_telecom(layer):
    raw={};assert not bind_explicit_telecom_vocabulary(raw,[p('a',layer,LineString([(0,0),(10,10)]))])['rules']
    assert not raw


@pytest.mark.parametrize('scale',[.01,1,1000])
def test_sheet_contract_recovers_only_thick_supported_routes_not_frame(tmp_path,scale):
    from cad2gis.sheet_legend_contract import recover_sheet_routes
    from cad2gis.rule_engine import RuleEngine
    doc=ezdxf.new(); ms=doc.modelspace(); block=doc.blocks.new('电力杆'); block.add_circle((0,0),.2)
    frame=ms.add_lwpolyline([(0,0),(100*scale,0),(100*scale,100*scale),(0,100*scale)],close=True,dxfattribs={'layer':'Mixed Sheet'})
    ms.add_lwpolyline([(5*scale,40*scale),(90*scale,40*scale)],dxfattribs={'layer':'Mixed Sheet'})
    expected=[]
    for i in range(4):
        x=(10+20*i)*scale;ms.add_blockref('电力杆',(x,50*scale))
        if i<3:expected.append(ms.add_lwpolyline([(x,50*scale),(x+20*scale,50*scale)],dxfattribs={'layer':'Mixed Sheet','const_width':.7*scale}).dxf.handle)
    # A thick duplicate outside the annotated sheet has no authority.
    outside=ms.add_lwpolyline([(300*scale,50*scale),(400*scale,50*scale)],dxfattribs={'const_width':.7*scale})
    path=tmp_path/'sheet.dxf';doc.saveas(path)
    annotations=[p('t','0',Point(10*scale,10*scale),'(粗)光缆'),p('s','0',Point(10*scale,20*scale),'(细)街道'),p('n','0',Point(70*scale,20*scale),'本工程布放24芯光缆700米')]
    primitives=[];report=recover_sheet_routes(path,primitives,annotations,source_sha256='a'*64)
    assert report['status']=='SOURCE_CONTRACT_BOUND'
    assert {h for h,r in report['selected'].items() if r['target']=='CABLE'}==set(expected)
    assert frame.dxf.handle not in report['selected'] and outside.dxf.handle not in report['selected']
    assert len(primitives)==7
    assert all(p.block_attrs['layout_role']=='PHYSICAL' for p in primitives)
    assert recover_sheet_routes(path,[],annotations[:-1],source_sha256='a'*64)['status']=='NO_CONTRACT'
