import json
import ezdxf
from cad2gis.source_context import source_context,filename_evidence
from cad2gis.intake import inspect_drawing


def test_filename_supplies_display_context_not_asset_code():
    value=filename_evidence('DS-02 重庆通信总平面布置图.dwg')
    assert value['sheet_id_candidate']=='DS-02'
    assert value['drawing_role_candidate']=='overall_plan'
    assert value['country_candidates']==['CHN']
    assert value['authority']=='CONTEXT_ONLY' and 'CODE' not in value


def test_guessed_crs_cannot_select_country_or_profile():
    value=source_context('unknown.dwg',{'coord_type':'web_mercator_likely','center':[13684000,69000]})
    assert value['country_region']['status']=='UNKNOWN'
    assert not value['country_region']['profile_autoload']


def test_country_conflict_is_visible_not_overwritten():
    value=source_context('China.dwg',{'center':[106.8,-6.2],'embedded_geodata':{'coordinate_type':3,'epsg':4326}})
    assert value['country_region']['candidates'][0]['code']=='IDN'
    assert value['country_region']['status']=='FILENAME_COORDINATE_CONFLICT'


def test_default_local_grid_anchor_uses_declared_transform_of_extent():
    value=source_context('unknown.dwg',{'center':[106.8,-6.2],'embedded_geodata':{'coordinate_type':1,
        'epsg':4326,'reference_point':[0,0],'design_point':[0,0],'north_direction':[0,1]}})
    assert value['country_region']['candidates'][0]['code']=='IDN'


def test_renamed_byte_identical_source_refreshes_filename_without_reparse(tmp_path):
    first=tmp_path/'DS-02 重庆总平面.dxf';second=tmp_path/'renamed.dxf'
    doc=ezdxf.new();doc.modelspace().add_line((0,0),(10,20));doc.saveas(first)
    before=inspect_drawing(first,cache_root=tmp_path/'cache');second.write_bytes(first.read_bytes())
    after=inspect_drawing(second,cache_root=tmp_path/'cache')
    assert before['source_sha256']==after['source_sha256']
    assert before['source_context']['filename']['sheet_id_candidate']=='DS-02'
    assert after['source_context']['filename']['sheet_id_candidate'] is None
    assert after['source_context']['filename']['filename']=='renamed.dxf'
def test_named_source_area_requires_two_independent_clues_without_crs_inference():
    from cad2gis.source_context import locate_source_area
    from cad2gis.models import CADPrimitive
    from shapely.geometry import Point
    a = [CADPrimitive('road','TEXT','text',Point(0,0),text_content='东丁公路'),
         CADPrimitive('hospital','TEXT','text',Point(1,1),text_content='东溪镇中心卫生院')]
    assert locate_source_area(a[:1])['status']=='NO_AREA_MATCH'
    result=locate_source_area(a)
    assert result['status']=='AREA_IDENTIFIED'
    assert result['matches'][0]['id']=='CN-CQ-Qijiang-Dongxi'
    assert not result['asset_transform_applied'] and not result['source_epsg_inferred']


def test_wuhan_street_block_uses_source_clues_and_normalizes_spaced_labels():
    from cad2gis.source_context import locate_source_area
    from cad2gis.models import CADPrimitive
    from shapely.geometry import Point
    def a(h,text):return CADPrimitive(h,'TEXT','文字',Point(0,0),text_content=text)
    r=locate_source_area([a('1','富源里'),a('2','民主一街'),a('3','前进一路')])
    assert r['scope']=='STREET_BLOCK' and r['matches'][0]['geometry_wgs84']['type']=='Polygon'
    r=locate_source_area([a('1','天\n门\n墩'),a('2','长 江 日 报 路')])
    assert r['scope']=='NAMED_STREET_JUNCTION'
    assert r['matches'][0]['source_evidence'][1][0]['text']=='长 江 日 报 路'
