import ezdxf
import pytest
import json
from pathlib import Path
from cad2gis.crs_resolution import resolve_source_crs
from cad2gis.utils import detect_crs


def test_source_epsg_beats_default_and_low_tier_location():
    r=resolve_source_crs({'embedded_geodata':{'epsg':32749},'candidate_epsg':[3857],
                         'location':{'country':'China'}},configured=4547)
    assert r['selected_epsg']==32749 and not r['location_context_can_override_epsg']


def test_explicit_epsg_conflict_is_not_silently_overwritten():
    with pytest.raises(ValueError,match='冲突'):
        resolve_source_crs({'embedded_geodata':{'epsg':32749}},configured=4547,explicit=True)


def test_text_declaration_is_actually_used_ahead_of_magnitude():
    d=ezdxf.new();d.modelspace().add_line((500000,3300000),(500100,3300100))
    d.modelspace().add_text('本图坐标系 EPSG:4547',dxfattribs={'insert':(500010,3300010)})
    r=detect_crs(d)
    assert r['detected_epsg']==4547 and r['priority_resolution']['authority']=='SOURCE_TEXT_EPSG'


def test_magnitude_and_place_never_invent_epsg():
    assert resolve_source_crs({'candidate_epsg':[4547],'place':'武汉'})['selected_epsg'] is None


@pytest.mark.parametrize('scale',[0,-1,float('nan')])
def test_invalid_local_scale_rejects_before_geometry_transform(scale):
    with pytest.raises(ValueError,match='无效'):
        resolve_source_crs({'embedded_geodata':dict(epsg=32749,requires_local_grid_transform=True,
            design_point=[0,0],reference_point=[600000,9200000],north_direction=[0,1],horizontal_unit_scale=scale)})


def test_epsg_does_not_replace_local_transform():
    with pytest.raises(ValueError,match='不完整'):
        resolve_source_crs({'embedded_geodata':{'epsg':32749,'requires_local_grid_transform':True}})


def test_empty_georeferenced_document_retains_declaration():
    d=ezdxf.new('R2013');g=d.modelspace().new_geodata()
    g.coordinate_system_definition='<Dictionary><ProjectedCoordinateSystem id="test"/><Alias id="3857"><Namespace>EPSG Code</Namespace><ObjectId>test</ObjectId></Alias></Dictionary>'
    g.dxf.coordinate_type=2
    r=detect_crs(d)
    assert r['detected_epsg']==3857


def test_wkt_root_epsg_wins_over_nested_geographic_epsg():
    from pyproj import CRS
    from cad2gis.crs_resolution import embedded_epsg
    assert embedded_epsg(CRS.from_epsg(3857).to_wkt(version='WKT1_GDAL'))==3857


def test_xml_projected_alias_ignores_unrelated_geographic_and_datum_aliases():
    from cad2gis.crs_resolution import embedded_epsg
    xml='''<Dictionary><GeographicCoordinateSystem id="geo"/>
    <ProjectedCoordinateSystem id="grid"/><Alias id="4326"><Namespace>EPSG</Namespace><ObjectId>geo</ObjectId></Alias>
    <Alias id="6326"><Namespace>EPSG</Namespace><ObjectId>datum</ObjectId></Alias>
    <Alias id="32749"><Namespace>EPSG</Namespace><ObjectId>grid</ObjectId></Alias></Dictionary>'''
    assert embedded_epsg(xml)==32749


@pytest.mark.parametrize('sample',json.loads((Path(__file__).parent/'fixtures/crs/retained_geodata.json').read_text(encoding='utf8')),ids=lambda s:s['id'])
def test_retained_drawing_real_autodesk_geodata(sample):
    from cad2gis.crs_resolution import embedded_epsg
    assert embedded_epsg(sample['definition'])==sample['expected_epsg']
    doc=ezdxf.new('R2013');geodata=doc.modelspace().new_geodata()
    geodata.coordinate_system_definition=sample['definition'];geodata.dxf.coordinate_type=2
    assert detect_crs(doc)['detected_epsg']==sample['expected_epsg']
