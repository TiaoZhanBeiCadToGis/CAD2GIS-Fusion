import importlib.util
from pathlib import Path
from copy import deepcopy
import pytest
from shapely.geometry import Polygon,MultiPolygon,Point,box,mapping,shape
spec=importlib.util.spec_from_file_location('build_editable_plan_draft',Path(__file__).with_name('build_editable_plan_draft.py'));m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)

def feature(code,g,imb):return dict(type='Feature',geometry=mapping(g),properties=dict(CODE=code,fixed_owner_reference={'analysis_geometry':mapping(imb)},source_pbos=[dict(CODE='P',geometry=mapping(Point(40,40)))],source_building_contract={'riser_geometries':[]},source_owned_terminal_cables=[]))

def test_roof_size_proxy_replaces_oversized_mask_and_centroid_position_is_explicit_draft():
 surface=dict(crs='EPSG:32629',layers={'buildings':[feature('A',box(0,0,30,30),Point(1,1))],'shared_boundary_corridors':[]})
 history=dict(building_faces=[dict(imb_code='A',geometry=mapping(box(0,0,20,10)))])
 before=deepcopy(surface);r=m.build_draft_faces(surface,{'roof_observations':{}},history)
 new=shape(r['surface']['layers']['buildings'][0]['geometry'])
 assert new.area==200 and new.centroid.distance(Point(15,15))<1e-8
 assert not new.covers(Point(1,1)) and r['issues']['uncovered_imb']
 assert r['ledger'][0]['positioning']=='LOCAL_CENTROID_ALIGNMENT_DRAFT' and surface==before

def test_detached_roof_parts_removed_but_true_u_recess_preserved():
 u=Polygon([(0,0),(12,0),(12,10),(9,10),(9,4),(3,4),(3,10),(0,10)])
 surf=dict(crs='EPSG:32629',layers={'buildings':[feature('A',u,Point(1,1))],'shared_boundary_corridors':[]})
 hist=dict(building_faces=[dict(imb_code='A',geometry=mapping(MultiPolygon([u,box(20,0,20.1,15)])))])
 r=m.build_draft_faces(surf,{'roof_observations':{}},hist);g=shape(r['surface']['layers']['buildings'][0]['geometry'])
 assert g.equals(u) and g.geom_type=='Polygon' and not g.covers(Point(5,8))
 assert r['ledger'][0]['removed_detached_roof_parts']==1

def test_pair_partition_preserves_roof_union_and_full_perpendicular_common_boundary():
 faces={'a':box(0,0,10,10),'b':box(10,0,20,10)};r=m.partition_pair_draft(faces,['a','b'],0)
 a,b=r['faces']['a'],r['faces']['b'];common=a.boundary.intersection(b.boundary)
 assert common.geom_type=='LineString' and common.length==10 and a.union(b).equals(faces['a'].union(faces['b']))
 assert r['old_outer_joint_locked'] is False and a.intersection(b).area==0

def test_coherent_group_position_does_not_create_neighbour_overlap_from_individual_centroid_offsets():
 a='JAD-MAR-BAT-0001';b='JAD-MAR-BAT-0002'
 surf=dict(crs='EPSG:32629',layers={'buildings':[feature(a,box(0,0,30,10),Point(5,5)),feature(b,box(20,0,40,10),Point(30,5))],'shared_boundary_corridors':[]})
 hist=dict(building_faces=[dict(imb_code=a,geometry=mapping(box(0,0,20,10))),dict(imb_code=b,geometry=mapping(box(20,0,40,10)))])
 r=m.build_draft_faces(surf,{'roof_observations':{}},hist)
 assert not r['issues']['positive_owner_overlaps']
 assert all(shape(f['geometry']).area==200 for f in r['surface']['layers']['buildings'])
 assert len(r['draft_shared_boundary_candidates'])==1
 assert r['draft_shared_boundary_candidates'][0]['properties']['requires_fresh_portal_admission']
