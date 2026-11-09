import importlib.util
from pathlib import Path
from copy import deepcopy
import pytest
from shapely.geometry import Polygon,Point,LineString,box,mapping,shape
spec=importlib.util.spec_from_file_location('plan_roof_ground_reference',Path(__file__).with_name('plan_roof_ground_reference.py'));m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)

def roof(g):
 return dict(geometry=mapping(g),geometry_role='ROOF_OUTLINE_SIZE_REFERENCE',evidence_kind='VISIBLE_ROOF_PLANE_CONTOUR',source_refs=[dict(path='frozen-esri.tif',sha256='a'*64)],field_verified=False,human_reviewed=False)

def ground(roof_edge,baseline,roof_anchor,ground_anchor):
 return dict(geometry=mapping(baseline),evidence_kind='VISIBLE_GROUND_CONTACT_BASELINE',roof_edge_geometry=mapping(roof_edge),roof_anchor_geometry=mapping(roof_anchor),ground_anchor_geometry=mapping(ground_anchor),anchor_evidence_kind='VISIBLE_CORRESPONDING_FACADE_CORNER',source_refs=[dict(path='frozen-esri.tif',sha256='a'*64)])

def test_building_mask_cannot_be_used_as_roof_size_measurement():
 obs=roof(box(0,0,20,10));obs['geometry_role']='BUILDING_MODEL_CANDIDATE';obs['evidence_kind']='BUILDING_FULL_MASK'
 result=m.review_building_reference(box(0,0,25,15),roof_observation=obs)
 assert result['status']=='PENDING_ROOF_SIZE_EVIDENCE' and result['ground_candidate_geometry'] is None

def test_oversized_wall_projection_requires_individual_roof_size_correction():
 result=m.review_building_reference(box(0,0,25,15),roof_observation=roof(box(0,0,20,10)))
 assert result['size_action']=='REVIEW_REPLACE_SIZE_FROM_ROOF'
 assert result['roof_metrics']['long_span_m']==20 and result['roof_metrics']['short_span_m']==10
 assert result['ground_candidate_geometry'] is None and 'VISIBLE_GROUND_POSITION_REQUIRED' in result['pending']

def test_already_matching_building_is_kept_without_global_shrink():
 g=box(0,0,20,10);result=m.review_building_reference(g,roof_observation=roof(g))
 assert result['size_action']=='KEEP_CURRENT_SIZE' and result['current_geometry_unchanged']

def test_confirmed_baseline_and_corresponding_corner_allow_rigid_position_only():
 g=Polygon([(0,0),(12,0),(12,10),(9,10),(9,4),(3,4),(3,10),(0,10)])
 obs=ground(LineString([(0,0),(12,0)]),LineString([(30,40),(42,40)]),Point(0,0),Point(30,40))
 result=m.review_building_reference(box(30,40,45,52),roof_observation=roof(g),ground_observation=obs)
 candidate=shape(result['ground_candidate_geometry'])
 assert candidate.area==pytest.approx(g.area) and len(candidate.exterior.coords)==len(g.exterior.coords)
 assert not candidate.covers(Point(36,48)) and result['placement']['height_inferred_m'] is None
 assert result['placement']['uniform_scale']==1

def test_baseline_direction_without_corresponding_visible_corner_cannot_guess_offset():
 obs=ground(LineString([(0,0),(20,0)]),LineString([(30,40),(50,40)]),Point(0,0),Point(30,40));obs.pop('ground_anchor_geometry')
 result=m.review_building_reference(box(0,0,25,15),roof_observation=roof(box(0,0,20,10)),ground_observation=obs)
 assert result['ground_candidate_geometry'] is None and 'CORRESPONDING_VISIBLE_GROUND_CORNER_REQUIRED' in result['pending']

def test_fixed_imb_outside_measured_ground_candidate_is_pending_not_a_face_extension():
 obs=ground(LineString([(0,0),(20,0)]),LineString([(30,40),(50,40)]),Point(0,0),Point(30,40))
 result=m.review_building_reference(box(30,40,55,55),roof_observation=roof(box(0,0,20,10)),ground_observation=obs,fixed_imb=Point(52,45))
 assert shape(result['ground_candidate_geometry']).area==200
 assert 'FIXED_IMB_OUTSIDE_ROOF_SIZED_GROUND_PROPOSAL' in result['pending']

def test_inventory_keeps_fixed_assets_and_unobserved_building_geometry_unchanged():
 f=dict(type='Feature',geometry=mapping(box(0,0,25,15)),properties=dict(CODE='A',latest_roof_reference_geometry=mapping(box(0,0,22,12)),fixed_owner_reference=dict(analysis_geometry=mapping(Point(4,4)))))
 surface=dict(crs='EPSG:32629',layers=dict(buildings=[f]));fixed=[dict(layer='BOITE',geometry=mapping(Point(40,40)),properties={'CODE':'P'})];before=deepcopy((surface,fixed))
 result=m.build_reference_inventory(surface,fixed_assets=fixed)
 assert result['per_building'][0]['status']=='PENDING_ROOF_SIZE_EVIDENCE'
 assert (surface,fixed)==before and result['fixed_assets']==fixed
 assert result['applied_building_changes']==0


def test_old_visual_roof_hypothesis_is_listed_but_cannot_authorize_size_or_position():
 f=dict(type='Feature',geometry=mapping(box(0,0,25,15)),properties=dict(CODE='A'))
 surface=dict(crs='EPSG:32629',layers=dict(buildings=[f]))
 old={'A':dict(geometry=mapping(box(0,0,20,10)),geometry_role='HISTORICAL_VISUAL_ROOF_HYPOTHESIS')}
 result=m.build_reference_inventory(surface,historical_roof_hypotheses=old)
 row=result['per_building'][0]
 assert row['historical_current_area_ratio']==pytest.approx(375/200)
 assert row['status']=='PENDING_ROOF_SIZE_EVIDENCE' and row['ground_candidate_geometry'] is None
 assert len(result['historical_size_hypotheses']['features'])==1 and not result['roof_size_references']['features']


def test_crosschecked_research_roof_contour_can_control_size_without_becoming_ground_truth():
 obs=roof(box(0,0,20,10));obs.update(geometry_role='ROOF_OUTLINE_SIZE_REFERENCE_RESEARCH',evidence_kind='MULTISOURCE_VISUAL_ROOF_CONTOUR_REVIEW',independent_ground_truth=False,uncertainty_m=None)
 obs['source_refs'].append(dict(provider='Google',path='google.tif',sha256='b'*64))
 result=m.review_building_reference(box(0,0,25,15),roof_observation=obs)
 assert result['roof_metrics']['area_m2']==200 and result['size_action']=='REVIEW_REPLACE_SIZE_FROM_ROOF'
 assert result['roof_evidence_level']=='CROSSCHECKED_RESEARCH_NOT_GROUND_TRUTH'
 assert result['ground_candidate_geometry'] is None and result['measured_uncertainty_m'] is None


def test_matching_outer_dimensions_do_not_hide_a_real_roof_recess():
 g=Polygon([(0,0),(20,0),(20,10),(12,10),(12,6),(8,6),(8,10),(0,10)])
 result=m.review_building_reference(box(0,0,20,10),roof_observation=roof(g))
 assert result['shape_action']=='REVIEW_RESTORE_ROOF_RECESS_FROM_REFERENCE'
 assert shape(result['roof_reference_geometry']).equals(g)


def test_two_nonparallel_ground_contacts_from_complementary_views_solve_position_without_height():
 obs=roof(box(0,0,20,10))
 contacts=[dict(geometry=mapping(LineString([(30,40),(50,40)])),roof_edge_geometry=mapping(LineString([(0,0),(20,0)])),evidence_kind='VISIBLE_GROUND_CONTACT_BASELINE',source_refs=[dict(provider='Google',path='g.tif',sha256='a'*64)]),dict(geometry=mapping(LineString([(50,40),(50,50)])),roof_edge_geometry=mapping(LineString([(20,0),(20,10)])),evidence_kind='VISIBLE_GROUND_CONTACT_BASELINE',source_refs=[dict(provider='Esri',path='e.tif',sha256='b'*64)])]
 result=m.review_building_reference(box(30,40,55,55),roof_observation=obs,ground_observations=contacts)
 assert shape(result['ground_candidate_geometry']).equals(box(30,40,50,50))
 assert result['placement']['constraint_rank']==2 and set(result['placement']['providers'])=={'Google','Esri'}
 assert result['placement']['height_inferred_m'] is None and result['placement']['uniform_scale']==1

def test_parallel_multiview_contacts_do_not_guess_remaining_translation():
 contacts=[dict(geometry=mapping(LineString([(30,40),(50,40)])),roof_edge_geometry=mapping(LineString([(0,0),(20,0)])),evidence_kind='VISIBLE_GROUND_CONTACT_BASELINE',source_refs=[dict(provider='Google',path='g.tif',sha256='a'*64)]),dict(geometry=mapping(LineString([(30,50),(50,50)])),roof_edge_geometry=mapping(LineString([(0,10),(20,10)])),evidence_kind='VISIBLE_GROUND_CONTACT_BASELINE',source_refs=[dict(provider='Esri',path='e.tif',sha256='b'*64)])]
 result=m.review_building_reference(box(30,40,55,55),roof_observation=roof(box(0,0,20,10)),ground_observations=contacts)
 assert result['ground_candidate_geometry'] is None and result['placement']['constraint_rank']==1
 assert 'PARALLEL_GROUND_BASELINES_LEAVE_ONE_POSITION_DOF' in result['pending']


def test_reference_geojson_declares_analysis_crs_instead_of_misreading_metres_as_degrees():
 f=dict(type='Feature',geometry=mapping(box(543000,3676000,543020,3676010)),properties=dict(CODE='A'))
 result=m.build_reference_inventory(dict(crs='EPSG:32629',layers=dict(buildings=[f])))
 assert result['historical_size_hypotheses']['crs']['properties']['name']=='EPSG:32629'


def test_plan_reference_cli_is_read_only_and_pending_without_ground(tmp_path):
 import json,hashlib
 source=tmp_path/'prepared';source.mkdir();output=tmp_path/'reference-audit';image=tmp_path/'image.tif';image.write_bytes(b'frozen image bytes')
 surface=dict(crs='EPSG:32629',layers=dict(buildings=[dict(type='Feature',properties=dict(CODE='A',fixed_owner_reference=dict(analysis_geometry=mapping(Point(4,4)))),geometry=mapping(box(0,0,25,15)))]))
 source_file=source/'design-surfaces.json';source_file.write_text(json.dumps(surface),'utf8');original=source_file.read_bytes()
 observation=roof(box(0,0,20,10));observation['source_refs']=[dict(path=str(image),sha256=hashlib.sha256(image.read_bytes()).hexdigest())]
 references=tmp_path/'roofs.json';references.write_text(json.dumps({'roof_observations':{'A':observation}}),'utf8')
 audit=m.run_request(dict(project_id='Plan',input_directory=str(source),output_directory=str(output),roof_references_file=str(references)))
 assert audit['status']=='PENDING_ROOF_OR_GROUND_REFERENCE' and audit['can_enter_solver'] is False
 assert source_file.read_bytes()==original and not (output/'admission.json').exists()
 assert json.loads((output/'roof-size-research-references.geojson').read_text('utf8'))['features']
 assert audit['ground_position_candidate_count']==0

def test_reference_cli_cannot_reprocess_eja_buildings(tmp_path):
 with pytest.raises(ValueError,match='PLAN_ONLY_ROOF_GROUND_REFERENCE_STAGE'):
  m.run_request(dict(project_id='EJA02',input_directory=str(tmp_path/'eja'),output_directory=str(tmp_path/'out'),roof_references_file=str(tmp_path/'r.json')))
 assert not (tmp_path/'out').exists()
