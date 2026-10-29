import json
from shapely.geometry import Point,LineString
from cad2gis.models import CADPrimitive,GISFeature
from cad2gis.source_symbol_contacts import restore_circle_contacts


def cable(h,points):return GISFeature(h,'光缆','4203011',geometry=LineString(points),layer='新建光缆')
def circle(h,center=(0,0),radius=2):return CADPrimitive(h,'CIRCLE','绘图',Point(center).buffer(radius,quad_segs=16))


def test_two_source_radial_contacts_join_and_follow_exact_derived_carrier():
    a=cable('a',[(-10,0),(-2,0)]);b=cable('b',[(2,0),(10,0)])
    derived=GISFeature('INF-a','管道','4204011',geometry=a.geometry,fixed_props={'SOURCE_CABLE_HANDLE':'a'})
    source=GISFeature('source','管道','4204011',geometry=a.geometry)
    original=a.geometry.wkt
    r=restore_circle_contacts([a,b,derived,source],[circle('p'),circle('duplicate')])
    assert r['repaired_endpoints']==2 and r['derived_carriers']==1
    assert a.geometry.coords[-1]==b.geometry.coords[0]==(0,0)
    assert derived.geometry.equals(a.geometry) and source.geometry.wkt==original
    assert a.fixed_props['PRE_SYMBOL_CONTACT_WKT']==original
    assert json.loads(a.fixed_props['SOURCE_SYMBOL_CONTACTS_JSON'])[0]['symbol_handles']==['p','duplicate']


def test_no_symbol_no_gap_filling():
    fs=[cable('a',[(-10,0),(-2,0)]),cable('b',[(2,0),(10,0)])]
    assert restore_circle_contacts(fs,[])['repaired_endpoints']==0


def test_nearby_circle_does_not_count_as_source_contact():
    fs=[cable('a',[(-10,0),(-2.1,0)]),cable('b',[(2.1,0),(10,0)])]
    assert restore_circle_contacts(fs,[circle('p')])['repaired_endpoints']==0


def test_tangent_lines_do_not_join_through_circle():
    fs=[cable('a',[(-2,-10),(-2,0)]),cable('b',[(2,0),(2,10)])]
    assert restore_circle_contacts(fs,[circle('p')])['repaired_endpoints']==0


def test_multiple_different_symbols_reject_competing_endpoint():
    fs=[cable('a',[(-10,0),(-2,0)]),cable('b',[(2,0),(10,0)])]
    r=restore_circle_contacts(fs,[circle('p'),circle('other',(1,0),3)])
    assert r['repaired_endpoints']==0 and r['rejected_competing_endpoints']==1


def test_repair_is_idempotent():
    fs=[cable('a',[(-10,0),(-2,0)]),cable('b',[(2,0),(10,0)])]
    restore_circle_contacts(fs,[circle('p')]);before=[f.geometry.wkb for f in fs]
    assert restore_circle_contacts(fs,[circle('p')])['repaired_endpoints']==0
    assert [f.geometry.wkb for f in fs]==before


def test_typed_pole_block_uses_its_circle_center_not_offset_insertion():
    ps=[CADPrimitive('pole','INSERT','0',Point(-.2,0),block_name='电力杆',
                     block_attrs={'symbol_circles':[{'center':[0,0],'radius':2}]})]
    pole=GISFeature('pole','技术点','4104011',geometry=Point(-.2,0))
    fs=[cable('a',[(-10,0),(-2,0)]),cable('b',[(2,0),(10,0)]),pole]
    result=restore_circle_contacts(fs,ps)
    assert result['repaired_endpoints']==2 and pole.geometry.equals(Point(0,0))
    assert pole.fixed_props['PRE_SYMBOL_POINT_WKT']=='POINT (-0.2 0)'


def test_invalid_prospective_route_rejects_whole_junction_without_moving_pole():
    pole=GISFeature('pole','技术点','4104011',geometry=Point(-.2,0))
    ps=[CADPrimitive('pole','INSERT','0',Point(-.2,0),block_name='电力杆',
        block_attrs={'symbol_circles':[{'center':[0,0],'radius':2}]})]
    # Extending the final segment to the circle center would cross the first.
    a=cable('a',[(-1,-1),(-1,1),(-10,1),(-10,0),(-2,0)])
    b=cable('b',[(2,0),(10,0)])
    before=[f.geometry.wkb for f in (a,b,pole)]
    assert restore_circle_contacts([a,b,pole],ps)['repaired_endpoints']==0
    assert [f.geometry.wkb for f in (a,b,pole)]==before
