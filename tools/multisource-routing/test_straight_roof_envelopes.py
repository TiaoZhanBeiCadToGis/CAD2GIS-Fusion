import importlib.util
from pathlib import Path
from shapely.geometry import Polygon,box,MultiPolygon,Point
from copy import deepcopy
import pytest

def module():
    spec=importlib.util.spec_from_file_location('straight_roof_fit',Path(__file__).with_name('straight_roof_envelopes.py'))
    m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m

def test_staircase_wall_becomes_one_straight_supported_edge_without_losing_roof():
    roof=Polygon([(0,0),(10,0),(10,8),(8,8),(8,8.2),(6,8.2),(6,8),(4,8),(4,8.15),(2,8.15),(2,8),(0,8)])
    result=module().fit_straight_envelope(roof,box(0,0,10,8),max_offset_m=.5)
    assert len(result['geometry'].exterior.coords)==5
    assert roof.difference(result['geometry']).area<1e-7 and result['proof']['observed_roof_removed_m2']<1e-7

def test_true_l_corner_is_retained_and_small_mask_fragment_included():
    ref=Polygon([(0,0),(10,0),(10,4),(4,4),(4,10),(0,10)])
    roof=MultiPolygon([ref,box(10.1,1,10.2,2)])
    result=module().fit_straight_envelope(roof,ref,max_offset_m=.5)
    assert result['geometry'].geom_type=='Polygon' and roof.difference(result['geometry']).area<1e-7
    assert not result['geometry'].covers(Point(8,8)) and len(result['geometry'].exterior.coords)==7

def test_large_displacement_requires_review_instead_of_unbounded_roof_growth():
    with pytest.raises(ValueError,match='WALL_EVIDENCE_OFFSET_EXCEEDED'):
        module().fit_straight_envelope(MultiPolygon([box(0,0,10,10),box(13,0,14,1)]),box(0,0,10,10),max_offset_m=.5)


def test_only_confirmed_adjacent_buildings_are_joined_with_one_shared_wall():
    m=module();a,b=box(0,0,10,10),box(0,12,10,22)
    left,right,proof=m.join_confirmed_facades(a,b)
    assert left.intersection(right).area<1e-7 and left.boundary.intersection(right.boundary).length>9.9
    assert a.difference(left).area<1e-7 and b.difference(right).area<1e-7
    assert proof['public_passage_created'] is False and not proof['shared_wall_position_surveyed']


def test_surface_repair_is_copy_only_and_preserves_real_concave_corners():
    from shapely.geometry import mapping,shape
    l=Polygon([(0,0),(10,0),(10,4),(4,4),(4,10),(0,10)])
    f=dict(type='Feature',geometry=mapping(l),properties=dict(CODE='L',latest_roof_reference_geometry=mapping(l)))
    surface=dict(layers=dict(buildings=[f]));before=deepcopy(surface)
    result=module().repair_research_facades(surface,dict(enabled=True,confirmed_adjacencies=[]))
    assert surface==before and shape(result['surface']['layers']['buildings'][0]['geometry']).equals(l)
    assert result['changed_owners']==[]


def test_road_reclip_only_allows_area_newly_occupied_by_corrected_building():
    m=module();road=box(0,0,20,4);old=box(5,4,10,10);new=box(5,3,10,10)
    assert m.is_building_only_road_reclip(road,road.difference(new),old,new)
    assert not m.is_building_only_road_reclip(road,road.difference(box(15,0,17,2)),old,new)
    assert not m.is_building_only_road_reclip(road,box(0,0,22,4),old,new)
