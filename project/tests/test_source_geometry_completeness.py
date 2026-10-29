import math
import ezdxf
import pytest
from cad2gis.source_geometry import decode_source_geometry,hatch_geometry
from cad2gis.source_replay import entity_geometry,build_index


def square(hatch,x,y,size,flags=1):
    hatch.paths.add_polyline_path([(x,y),(x+size,y),(x+size,y+size),(x,y+size)],is_closed=True,flags=flags)


@pytest.mark.parametrize('style,area,parts,holes',[(0,69,3,1),(1,65,2,1),(2,101,2,0)])
def test_hatch_nested_island_hole_and_separate_exteriors(style,area,parts,holes):
    doc=ezdxf.new();h=doc.modelspace().add_hatch(dxfattribs={'hatch_style':style})
    square(h,0,0,10);square(h,2,2,6,16);square(h,4,4,2,0);square(h,20,0,1)
    g,m=hatch_geometry(h)
    assert g.is_valid and g.area==pytest.approx(area)
    assert m['polygon_count']==parts and m['hole_count']==holes
    assert m['raw_boundary_count']==4
    assert not m.get('geometry_limitations')


def test_hatch_arc_edges_and_bulges_retain_curved_boundary():
    doc=ezdxf.new();h=doc.modelspace().add_hatch()
    p=h.paths.add_edge_path();p.add_arc((0,0),10,0,360)
    g,_=hatch_geometry(h)
    assert g.area==pytest.approx(math.pi*100,rel=.003)
    h2=doc.modelspace().add_hatch();h2.paths.add_polyline_path([(0,0,1),(10,0,1)],is_closed=True)
    g2,_=hatch_geometry(h2);assert g2.area==pytest.approx(math.pi*25,rel=.005)


def test_open_hatch_remains_explicit_boundary_review():
    doc=ezdxf.new();h=doc.modelspace().add_hatch();p=h.paths.add_edge_path();p.add_line((0,0),(3,0));p.add_line((3,0),(3,2))
    g,m=hatch_geometry(h)
    assert g.geom_type=='MultiLineString' and g.length==5
    assert 'OPEN_HATCH_BOUNDARY' in m['geometry_limitations']


def test_degenerate_line_is_source_point_without_fake_network_edge():
    doc=ezdxf.new();e=doc.modelspace().add_line((3,4),(3,4))
    g,m=decode_source_geometry(e,entity_geometry)
    assert g.geom_type=='Point' and tuple(g.coords)[0]==(3,4)
    assert m['representation']=='ZERO_LENGTH_LINE_AS_SOURCE_POINT'


def test_empty_and_single_vertex_polylines_never_invent_an_origin_point():
    doc=ezdxf.new()
    with pytest.raises(ValueError,match='NO_SOURCE_POSITION'):
        decode_source_geometry(doc.modelspace().add_lwpolyline([],close=True),entity_geometry)
    g,_=decode_source_geometry(doc.modelspace().add_lwpolyline([(7,8)],close=True),entity_geometry)
    assert g.geom_type=='Point' and tuple(g.coords)[0]==(7,8)


def test_mline_keeps_parallel_members_not_reference_centerline():
    doc=ezdxf.new();e=doc.modelspace().add_mline([(0,0),(10,0),(10,10)])
    g,m=decode_source_geometry(e,entity_geometry)
    assert g.geom_type=='MultiLineString' and len(g.geoms)>=4
    assert 'NOT_CABLE' in m['representation']
    assert g.bounds[1]<0 and g.bounds[3]>=10


def test_viewport_is_paper_geometry_and_retains_model_view_parameters():
    doc=ezdxf.new();v=doc.layouts.new('Sheet').add_viewport(center=(10,20),size=(8,6),view_center_point=(12345,67890),view_height=100)
    g,m=decode_source_geometry(v,entity_geometry)
    assert g.bounds==(6,17,14,23)
    assert m['viewport']['view_center_point'][:2]==[12345,67890]
    assert 'NOT_MODEL_GEOMETRY' in m['representation']


def test_nested_hatch_holes_are_transformed_without_mutating_source():
    doc=ezdxf.new();b=doc.blocks.new('RING');h=b.add_hatch();square(h,0,0,10);square(h,2,2,6,16)
    doc.modelspace().add_blockref('RING',(100,200),dxfattribs={'rotation':90,'xscale':2,'yscale':3})
    index=build_index(doc,source_sha256='a'*64,dxf_sha256='b'*64)
    record=next(r for r in index['records'] if r['type']=='HATCH')
    from shapely.geometry import shape
    g=shape(record['geometry_wcs'])
    assert g.area==pytest.approx(64*6) and len(g.interiors)==1
    assert len(h.paths)==2 and record['geometry_decode']['hole_count']==1


def test_crossed_hatch_recovers_both_even_odd_faces_and_source_trace():
    h=ezdxf.new().modelspace().add_hatch()
    h.paths.add_polyline_path([(0,0),(2,2),(0,2),(2,0)],is_closed=True)
    g,m=hatch_geometry(h)
    assert g.is_valid and g.area==pytest.approx(2)
    assert g.geom_type=='MultiPolygon' and len(g.geoms)==2
    assert m['fill_rule']=='EVEN_ODD_AFTER_STYLE_FILTER'
    assert m['source_boundary_traces'] and not m.get('geometry_limitations')


def test_overlapping_hatch_paths_follow_parity_not_union():
    h=ezdxf.new().modelspace().add_hatch()
    square(h,0,0,2);square(h,1,0,2)
    g,m=hatch_geometry(h)
    assert g.area==pytest.approx(4) and g.is_valid
    assert not g.contains(__import__('shapely').geometry.Point(1.5,1))
    assert not m.get('geometry_limitations')


def test_textbox_paths_are_source_evidence_not_fill_loops():
    h=ezdxf.new().modelspace().add_hatch()
    square(h,0,0,10);square(h,2,2,6,24);square(h,3,3,6,24)
    g,m=hatch_geometry(h)
    assert g.area==pytest.approx(100) and g.is_valid
    assert m['ignored_textbox_boundary_count']==2
    assert len(m['source_boundary_traces'])==3


def test_unordered_reversed_edges_close_by_source_endpoints_only():
    h=ezdxf.new().modelspace().add_hatch();p=h.paths.add_edge_path()
    p.add_line((0,0),(2,0));p.add_line((2,2),(0,2));p.add_line((0,0),(0,2));p.add_line((2,0),(2,2))
    g,m=hatch_geometry(h)
    assert g.area==pytest.approx(4) and g.is_valid
    assert not m.get('geometry_limitations')


def test_roundoff_at_hatch_edge_endpoints_is_canonicalized_without_mutation():
    h=ezdxf.new().modelspace().add_hatch();p=h.paths.add_edge_path()
    p.add_line((10000,10000),(10002,10000));p.add_line((10002+1e-10,10000),(10001,10002));p.add_line((10001,10002),(10000,10000+1e-10))
    original=[(tuple(e.start),tuple(e.end)) for e in p.edges]
    g,m=hatch_geometry(h)
    assert g.is_valid and g.area==pytest.approx(2)
    assert m['endpoint_normalization']['max_displacement']<1e-7
    assert m['endpoint_normalization']['moved_endpoint_count']>0
    assert [(tuple(e.start),tuple(e.end)) for e in p.edges]==original


def test_identical_hatch_loops_have_empty_parity_fill_with_source_boundaries():
    h=ezdxf.new().modelspace().add_hatch();square(h,0,0,2);square(h,0,0,2)
    g,m=hatch_geometry(h)
    assert m['filled_area']==0 and m['representation']=='COMPLETE_EMPTY_FILL_WITH_SOURCE_BOUNDARIES'
    assert not m.get('geometry_limitations') and not g.is_empty


def test_touching_hole_is_recovered_without_invalid_polygon():
    h=ezdxf.new().modelspace().add_hatch();square(h,0,0,10)
    h.paths.add_polyline_path([(0,5),(3,3),(3,7)],is_closed=True,flags=16)
    g,m=hatch_geometry(h)
    assert g.is_valid and g.area==pytest.approx(94)
    assert not m.get('geometry_limitations')


def test_open_small_source_gap_is_not_closed_by_curve_flattening_tolerance():
    h=ezdxf.new().modelspace().add_hatch();p=h.paths.add_edge_path()
    p.add_line((0,0),(2,0));p.add_line((2,0),(2,2));p.add_line((2,2),(0,.003))
    g,m=hatch_geometry(h)
    assert 'OPEN_HATCH_BOUNDARY' in m['geometry_limitations']
    assert m['open_boundary_evidence'][0]['nearest_unmatched_endpoint_distance']==pytest.approx(.003)


def test_hatch_fit_point_spline_preserves_native_curve_without_control_points():
    h=ezdxf.new().modelspace().add_hatch();p=h.paths.add_edge_path()
    p.add_spline(fit_points=[(0,0),(1,1),(2,0)]);p.add_line((2,0),(0,0))
    g,m=hatch_geometry(h)
    assert g.is_valid and 1<g.area<2
    assert g.bounds==pytest.approx((0,0,2,1))
    assert not m.get('geometry_limitations')


def test_hatch_unclamped_spline_uses_native_knot_domain_not_control_endpoints():
    h=ezdxf.new().modelspace().add_hatch();p=h.paths.add_edge_path()
    p.add_spline(control_points=[(0,0),(1,2),(3,2),(4,0)],knot_values=list(range(7)),degree=2)
    p.add_line((3.5,1),(.5,1))
    g,m=hatch_geometry(h)
    assert g.is_valid and g.area==pytest.approx(13/6,abs=.03)
    assert g.bounds==pytest.approx((.5,1,3.5,2))
    assert not m.get('geometry_limitations')


def test_crossing_terminal_overshoots_recover_unique_native_closed_face():
    h=ezdxf.new().modelspace().add_hatch();p=h.paths.add_edge_path()
    for a,b in [((0,-.2),(0,2)),((0,2),(2,2)),((2,2),(2,0)),((2,0),(-.1,0))]:p.add_line(a,b)
    g,m=hatch_geometry(h)
    assert g.is_valid and g.area==pytest.approx(4)
    assert m['geometry_limitations']==['SOURCE_HATCH_TERMINAL_OVERSHOOTS_PRESERVED']
    assert m['representation']=='RECOVERED_SOURCE_CLOSED_FACE_WITH_OPEN_SPURS'
    proof=m['source_closed_face_recovery'][0]
    assert proof['new_edge_count']==0 and proof['residual_spur_count']==2
    assert proof['residual_spur_length']==pytest.approx(.3)
    assert proof['source_spurs_wkt']


def test_closed_face_with_unrelated_open_stroke_remains_unresolved():
    h=ezdxf.new().modelspace().add_hatch();p=h.paths.add_edge_path()
    for a,b in [((0,0),(0,2)),((0,2),(2,2)),((2,2),(2,0)),((2,0),(0,0)),((3,0),(4,0))]:p.add_line(a,b)
    g,m=hatch_geometry(h)
    assert 'OPEN_HATCH_BOUNDARY' in m['geometry_limitations']


def test_open_spur_crossing_inside_face_is_not_treated_as_terminal_overshoot():
    h=ezdxf.new().modelspace().add_hatch();p=h.paths.add_edge_path()
    for a,b in [((0,-1),(0,2)),((0,2),(2,2)),((2,2),(2,0)),((2,0),(-1,0)),((0,0),(1,1))]:p.add_line(a,b)
    g,m=hatch_geometry(h)
    assert 'OPEN_HATCH_BOUNDARY' in m['geometry_limitations']
    assert g.geom_type=='MultiLineString'


@pytest.mark.parametrize('extra',[
    [((3,0),(3,2)),((3,2),(5,2)),((5,2),(5,0)),((5,0),(3,0))],
    [((3,0),(3,2)),((3,2),(5,2)),((5,2),(5,0)),((5,0),(3,0)),((2,0),(3,0))],
    [((-1,1),(3,1))],
])
def test_overshoot_recovery_rejects_multiple_faces_cuts_or_nonterminal_crossing(extra):
    h=ezdxf.new().modelspace().add_hatch();p=h.paths.add_edge_path()
    for a,b in [((0,-.2),(0,2)),((0,2),(2,2)),((2,2),(2,0)),((2,0),(-.1,0)),*extra]:p.add_line(a,b)
    g,m=hatch_geometry(h)
    assert 'OPEN_HATCH_BOUNDARY' in m['geometry_limitations']
    assert g.geom_type=='MultiLineString'
    assert not m.get('source_closed_face_recovery')


def test_source_spurs_at_different_face_corners_do_not_choose_a_closure():
    h=ezdxf.new().modelspace().add_hatch();p=h.paths.add_edge_path()
    for a,b in [((0,0),(0,2)),((0,2),(2,2)),((2,2),(2,0)),((2,0),(0,0)),((0,0),(-1,0)),((2,2),(3,2))]:p.add_line(a,b)
    g,m=hatch_geometry(h)
    assert 'OPEN_HATCH_BOUNDARY' in m['geometry_limitations']
    assert g.geom_type=='MultiLineString'


def test_overshoot_recovery_does_not_erase_duplicate_loop_parity():
    h=ezdxf.new().modelspace().add_hatch();p=h.paths.add_edge_path()
    edges=[((0,0),(0,2)),((0,2),(2,2)),((2,2),(2,0)),((2,0),(0,0))]
    for a,b in [*edges,*edges,((0,0),(0,-.2)),((0,0),(-.1,0))]:p.add_line(a,b)
    g,m=hatch_geometry(h)
    assert g.area==0 and not m.get('source_closed_face_recovery')
    assert 'OPEN_HATCH_BOUNDARY' in m['geometry_limitations']


def test_hatch_spline_flattening_does_not_skip_cubic_inflection():
    from cad2gis.source_geometry import _hatch_spline_points
    from shapely.geometry import LineString,Point
    h=ezdxf.new().modelspace().add_hatch();p=h.paths.add_edge_path()
    edge=p.add_spline(control_points=[(0,-1.953125),(1/3,13.671875),(2/3,-95.703125),(1,669.921875)],
                      knot_values=[0,0,0,0,1,1,1,1],degree=3)
    g=LineString(_hatch_spline_points(edge,h.ocs(),0))
    assert max(g.distance(Point(i/1000,1000*(i/1000-.125)**3)) for i in range(1001))<=.01


def test_overshoot_recovery_preserves_repeated_loop_inside_one_spline_trace():
    h=ezdxf.new().modelspace().add_hatch();p=h.paths.add_edge_path()
    p.add_spline(control_points=[(0,0),(0,2),(2,2),(2,0),(0,0),(0,2),(2,2),(2,0),(0,0)],
                 knot_values=[0,0,1,2,3,4,5,6,7,8,8],degree=1)
    p.add_line((0,0),(0,-.2));p.add_line((0,0),(-.1,0))
    g,m=hatch_geometry(h)
    assert g.area==0 and not m.get('source_closed_face_recovery')
    assert 'OPEN_HATCH_BOUNDARY' in m['geometry_limitations']
