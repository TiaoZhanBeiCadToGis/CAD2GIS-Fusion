import importlib.util
from copy import deepcopy
from pathlib import Path
import pytest
from shapely.affinity import rotate
from shapely.geometry import Polygon,MultiPolygon,Point,LineString,box,mapping,shape

spec=importlib.util.spec_from_file_location('plan_ground_footprints',Path(__file__).with_name('plan_ground_footprints.py'))
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)

def test_detached_primary_strip_does_not_survive_as_a_second_building_part():
    body=box(0,0,10,10);strip=box(12,0,12.15,15)
    result=module.fit_ground_body(MultiPolygon([body,strip]),Point(5,5),axis_degrees=0)
    assert result['geometry'].geom_type=='Polygon'
    assert result['geometry'].equals(body)
    assert result['ledger']['discarded_detached_parts']==1

def test_continuous_pixel_stair_facade_becomes_one_straight_edge():
    xy=[(0,0),(10,0),*[(10+(.2 if i%2 else -.2),i) for i in range(1,10)],(10,10),(0,10)]
    result=module.fit_ground_body(Polygon(xy),Point(4,4),axis_degrees=0)
    new=result['geometry']
    assert new.is_valid and len(new.exterior.coords)==5
    assert new.area==pytest.approx(100,abs=2)

def test_true_rotated_u_recess_and_courtyard_hole_are_not_convex_filled():
    u=Polygon([(0,0),(12,0),(12,10),(9,10),(9,4),(3,4),(3,10),(0,10)])
    u=rotate(u,37,origin=(0,0));point=rotate(Point(1,2),37,origin=(0,0))
    new=module.fit_ground_body(u,point,axis_degrees=37)['geometry']
    assert new.symmetric_difference(u).area<1e-6
    assert not new.covers(rotate(Point(5,8),37,origin=(0,0)))
    holed=Polygon(box(0,0,12,12).exterior.coords,holes=[box(4,4,8,8).exterior.coords])
    new=module.fit_ground_body(holed,Point(2,2),axis_degrees=0)['geometry']
    assert len(new.interiors)==1 and not new.covers(Point(6,6))

def test_imb_on_small_detached_strip_is_covered_by_whole_facade_not_a_point_wedge():
    body=box(0,0,10,10);strip=box(10.12,0,10.3,8);imb=Point(10.135,5)
    new=module.fit_ground_body(MultiPolygon([body,strip]),imb,axis_degrees=0,ground_baselines=[{'coordinates':[(10.135,0),(10.135,10)],'evidence':'visible-ground-wall-test'}])['geometry']
    assert new.geom_type=='Polygon' and new.covers(imb)
    assert len(new.exterior.coords)==5
    assert new.area==pytest.approx(101.35,abs=.001)
    assert not new.covers(Point(10.25,7))

def test_far_imb_requires_visible_ground_baseline_evidence_not_automatic_extension():
    with pytest.raises(ValueError,match='IMB_GROUND_BASELINE_REVIEW_REQUIRED'):
        module.fit_ground_body(box(0,0,10,10),Point(15,5),axis_degrees=0)

def test_pbo_positions_do_not_grow_a_face_and_fixed_asset_records_are_unchanged():
    body=MultiPolygon([box(0,0,10,10),box(12,0,12.1,12)])
    feature={'type':'Feature','properties':{'CODE':'A','fixed_owner_reference':{'analysis_geometry':mapping(Point(5,5))},'source_pbos':[{'CODE':'PBO-A','geometry':mapping(Point(12.05,8))}],'source_building_contract':{'slots':[{'geometry':mapping(Point(12.05,8))}]}},'geometry':mapping(body)}
    surface={'crs':'EPSG:32629','layers':{'buildings':[feature],'shared_boundary_source_roofs':[deepcopy(feature)],'shared_boundary_corridors':[],'roads':[]},'routing_policy':{'building_boundary_tolerance_m':0,'road_boundary_tolerance_m':1}}
    admission={'fixed_assets':[{'layer':'IMB','properties':{'CODE':'A'},'geometry':mapping(Point(5,5))},{'layer':'BOITE','properties':{'CODE':'PBO-A'},'geometry':mapping(Point(12.05,8))}],'status':'BLOCKED'}
    before=deepcopy((surface,admission));out=module.reconstruct_plan_ground_footprints(surface,admission,config={'expected_buildings':1,'axis_overrides':{'A':0}})
    new=shape(out['design_surfaces']['layers']['buildings'][0]['geometry'])
    assert new.geom_type=='Polygon' and not new.covers(Point(12.05,8))
    assert out['validation']['one_polygon_per_imb'] is True
    assert (surface,admission)==before
    assert out['fixed_assets']==admission['fixed_assets']


def test_oblique_major_corner_is_not_forced_to_a_rectangle():
    g=Polygon([(0,0),(20,0),(4,9),(0,8)])
    out=module.fit_ground_body(g,Point(2,3),axis_degrees=0)['geometry']
    assert out.symmetric_difference(g).area < 1e-6

def test_subpixel_hole_is_preserved_without_crashing_facade_fit():
    g=Polygon(box(0,0,10,10).exterior.coords,holes=[[(2,2),(2.001,2),(2,2.001)]])
    out=module.fit_ground_body(g,Point(5,5),axis_degrees=0)['geometry']
    assert len(out.interiors)==1


def test_paired_facades_share_one_line_without_overlap_or_lost_union():
    a=box(0,0,10.2,10);b=box(9.8,0,20,10)
    out=module.partition_paired_bodies(a,b,LineString([(10,0),(10,10)]),Point(5,5),Point(15,5))
    assert out[0].intersection(out[1]).area < 1e-8
    assert out[0].union(out[1]).equals(a.union(b))
    assert out[0].boundary.intersection(out[1].boundary).equals(LineString([(10,0),(10,10)]))


def test_short_uncertain_facade_step_merges_into_continuous_wall():
    g=Polygon([(0,0),(10,0),(10,8),(11.1,8),(11.1,10),(0,10)])
    out=module.fit_ground_body(g,Point(5,5),axis_degrees=0)['geometry']
    assert len(out.exterior.coords)==5



def test_reconcile_coverage_removes_only_overlap_without_annexing_neighbour_wings():
    faces={'a':box(0,0,10.1,10),'b':box(10,0,20,10)}
    out=module.reconcile_face_coverage(faces,{'a':Point(5,5),'b':Point(15,5)})
    assert out['faces']['a'].intersection(out['faces']['b']).area<1e-8
    assert out['faces']['a'].union(out['faces']['b']).symmetric_difference(faces['a'].union(faces['b'])).area<1e-8
    assert all(g.geom_type=='Polygon' for g in out['faces'].values())


def test_attached_long_thin_ear_is_removed_without_buffering_main_body():
    body=box(0,0,10,10);ear=box(10,0,20,.15);g=body.union(ear)
    new=module.prune_thin_appendages(g)['geometry']
    assert new.equals(body)


def test_joint_facade_line_closes_fit_gap_consistently_on_both_owners():
    line=LineString([(10,0),(10,10)])
    a=module.align_facade_to_line(box(0,0,9.9,10),line,Point(5,5))
    b=module.align_facade_to_line(box(10.1,0,20,10),line,Point(15,5))
    assert a.boundary.intersection(b.boundary).equals(line)
    assert a.intersection(b).area==0


def test_cli_revalidates_actual_new_geometry_preserves_pending_and_does_not_copy_old_proof(tmp_path):
    import json
    source=tmp_path/'input';source.mkdir();output=tmp_path/'output'
    feature={'type':'Feature','properties':{'CODE':'A','fixed_owner_reference':{'analysis_geometry':mapping(Point(11,5))},'source_pbos':[]},'geometry':mapping(box(0,0,10,10))}
    surface={'crs':'EPSG:32629','layers':{'buildings':[feature],'shared_boundary_source_roofs':[],'shared_boundary_corridors':[],'roads':[],'routing_surface_candidates':[],'design_scope':[],'obstacles_static':[],'unknown_ground':[]}}
    fixed=[{'layer':'IMB','properties':{'CODE':'A'},'geometry':mapping(Point(11,5))}]
    (source/'design-surfaces.json').write_text(json.dumps(surface),'utf8');(source/'admission.json').write_text(json.dumps({'status':'BLOCKED','blocking_reasons':['UPSTREAM_EVIDENCE_NOT_CONFIRMED'],'fixed_assets':fixed}),'utf8');(source/'record.json').write_text(json.dumps({'crs':'EPSG:32629','layers':{}}),'utf8');(source/'prepared-proof.json').write_text('{}','utf8')
    (source/'design-surfaces-review-required.json').write_text(json.dumps(surface),'utf8')
    buildings=tmp_path/'buildings.json';buildings.write_text('{}','utf8');calls=[]
    def admit(record,**kwargs):
        calls.append((record,kwargs));return {'status':'ADMITTED_RESEARCH','blocking_reasons':[],'layers':{},'fixed_assets':kwargs['fixed_assets']}
    receipt=module.run_ground_request({'project_id':'Plan','input_directory':str(source),'output_directory':str(output),'buildings_file':str(buildings),'config':{'expected_buildings':1,'axis_overrides':{'A':0}},'accepted_research_assumptions':True},admission_builder=admit)
    assert len(calls)==1 and shape(calls[0][0]['layers']['building_ownership_envelopes'][0]['geometry']).geom_type=='Polygon'
    assert receipt['review_required'] is True
    assert json.loads((output/'admission.json').read_text('utf8'))['status']=='BLOCKED'
    assert 'UPSTREAM_EVIDENCE_NOT_CONFIRMED' in json.loads((output/'admission.json').read_text('utf8'))['blocking_reasons']
    assert any(ref['path'].endswith('design-surfaces-review-required.json') for ref in receipt['source_refs'])
    assert (output/'design-surfaces-review-required.json').exists() and not (output/'prepared-proof.json').exists()
    assert json.loads((output/'admission.json').read_text('utf8'))['fixed_assets']==json.loads(json.dumps(fixed))
