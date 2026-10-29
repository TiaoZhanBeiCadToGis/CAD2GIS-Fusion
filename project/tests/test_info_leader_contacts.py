import json
import pytest
from shapely.geometry import Point, LineString
from cad2gis.models import CADPrimitive, GISFeature
from cad2gis.info_leader_contacts import bind_info_leader_contacts
from cad2gis.source_walk_delivery import split_source_walks
from cad2gis.topology_builder import link_endpoints_to_devices


def source(h, kind, layer, g, **kwargs):
    return CADPrimitive(h, kind, layer, g, **kwargs)


def fixture():
    ps=[source('frame','INSERT','FAT_Info',Point(100,0),block_attrs={'symbol_bounds':[100,0,130,15], 'symbol_contact_vertices':[(100,0),(130,0),(100,15),(130,15)]}),
        source('leader','LWPOLYLINE','FAT_Info',LineString([(10,0),(100,0)])),
        source('pole','INSERT','NEW POLE 7m',Point(10,0)),
        source('wire','LWPOLYLINE','FO 24 CORE',LineString([(0,0),(10,0),(20,0)]))]
    annotations=[source('text','TEXT','FAT_Info',Point(105,10),text_content='ABC.011.A08')]
    fs=[GISFeature('fat','BOITE','4103011',geometry=Point(12,9),fixed_props={'CODE':'ABC.011.A08'}),
        GISFeature('pole','PTECH','4104011',geometry=Point(10,0),fixed_props={'CODE':'P008'}),
        GISFeature('wire','CABLE','4203011',geometry=ps[-1].geometry,fixed_props={})]
    return fs,ps,annotations


def test_long_source_info_leader_owns_mount_without_nearest_radius_guess():
    fs,ps,a=fixture();original=ps[-1].geometry.wkb
    result=bind_info_leader_contacts(fs,ps,a)
    assert len(result['resolved'])==1 and fs[0].geometry.equals(Point(10,0))
    assert fs[0].fixed_props['CODE_PTC']=='P008'
    assert ps[-1].geometry.wkb==original
    evidence=json.loads(fs[0].fixed_props['INFO_LEADER_CONTACT_JSON'])
    assert evidence['frame_handle']=='frame' and evidence['leader_handle']=='leader'
    split_source_walks(fs,source_primitives=ps)
    cables=[f for f in fs if f.standard_code=='4203011']
    assert len(cables)==2 and cables[0].fixed_props['EXTREMITE']=='ABC.011.A08'
    assert cables[1].fixed_props['ORIGINE']=='ABC.011.A08'


def test_owned_block_attribute_binds_info_leader_without_freestanding_text():
    fs,ps,a=fixture();ps[0].block_attrs['att_ASSET']='ABC.011.A08'
    result=bind_info_leader_contacts(fs,ps,[])
    assert len(result['resolved'])==1
    assert result['resolved'][0]['frame_attributes']=={'att_ASSET':'ABC.011.A08'}


@pytest.mark.parametrize('failure',['wrong_code','two_codes','leader_gap','pole_gap','two_walks','conflicting_support'])
def test_mount_requires_complete_unambiguous_source_chain(failure):
    fs,ps,a=fixture()
    if failure=='wrong_code':a[0].text_content='ABC.011.A09'
    if failure=='two_codes':
        a.append(source('other','TEXT','FAT_Info',Point(110,10),text_content='ABC.011.A09'))
        fs.append(GISFeature('other','BOITE','4103011',geometry=Point(11,8),fixed_props={'CODE':'ABC.011.A09'}))
    if failure=='leader_gap':ps[1].geometry=LineString([(10,0),(99.9,0)])
    if failure=='pole_gap':ps[2].geometry=Point(10,.1)
    if failure=='two_walks':ps.append(source('cross','LWPOLYLINE','FO 48 CORE',LineString([(10,-10),(10,10)])))
    if failure=='conflicting_support':fs[0].fixed_props['CODE_PTC']='P_OTHER'
    result=bind_info_leader_contacts(fs,ps,a)
    assert not result['resolved'] and fs[0].geometry.equals(Point(12,9))


def test_later_topology_cannot_relabel_missing_exact_source_walk_endpoint():
    fs,ps,a=fixture();split_source_walks(fs,source_primitives=ps)
    line=next(f for f in fs if f.standard_code=='4203011')
    link_endpoints_to_devices(fs,device_search_radius=25)
    assert not line.fixed_props.get('ORIGINE') and not line.fixed_props.get('EXTREMITE')
