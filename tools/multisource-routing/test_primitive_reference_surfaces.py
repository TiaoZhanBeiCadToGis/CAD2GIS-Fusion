import importlib.util
from pathlib import Path
from copy import deepcopy
import pytest
from shapely.geometry import Point,LineString,Polygon,box,mapping,shape
spec=importlib.util.spec_from_file_location('primitive_reference_surfaces',Path(__file__).with_name('primitive_reference_surfaces.py'));m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)

def feature(code,roof,imb,pbo):return dict(type='Feature',geometry=mapping(roof),properties=dict(CODE=code,latest_roof_reference_geometry=mapping(roof),fixed_owner_reference={'analysis_geometry':mapping(imb)},source_pbos=[dict(CODE=code+'-P',geometry=mapping(pbo))],source_building_contract={'riser_geometries':[]},source_owned_terminal_cables=[]))

def test_simple_owner_faces_include_fixed_anchors_avoid_foreign_and_each_other():
 fs=[feature('a',box(0,0,12,10),Point(3,5),Point(4,5)),feature('b',box(9,0,21,10),Point(16,5),Point(15,5))];before=deepcopy(fs)
 result=m.fit_owner_primitives(fs);a,b=[shape(f['geometry']) for f in result['features']]
 assert a.covers(Point(3,5)) and b.covers(Point(16,5))
 assert not a.covers(Point(15,5)) and not b.covers(Point(4,5)) and a.intersection(b).area<1e-6
 assert len(a.exterior.coords)<=5 and len(b.exterior.coords)<=5 and fs==before
 assert result['issues']['uncovered_imb']==[] and result['issues']['foreign_pbo']==[]

def test_b_partition_is_one_complete_perpendicular_wall_and_covers_owned_pbo():
 a='JAD-MAR-BAT-0008';b='JAD-MAR-BAT-0009'
 fs=[feature(a,box(0,0,10,10),Point(3,5),Point(11,5)),feature(b,box(10,0,20,10),Point(17,5),Point(14,5))]
 result=m.fit_owner_primitives(fs,b_frontage_degrees=0);ga,gb=[shape(f['geometry']) for f in result['features']];common=ga.boundary.intersection(gb.boundary)
 assert common.geom_type=='LineString' and common.length>1 and abs(common.coords[0][0]-common.coords[-1][0])<1e-7
 assert ga.covers(Point(11,5)) and not gb.covers(Point(11,5)) and ga.covers(Point(3,5)) and gb.covers(Point(17,5))

def test_roads_are_rectangular_parts_with_square_ends_and_union_t_junction():
 roads=[dict(type='Feature',geometry=mapping(LineString([(0,0),(20,0)])),properties=dict(highway='residential')),dict(type='Feature',geometry=mapping(LineString([(10,0),(10,15)])),properties=dict(highway='residential'))]
 result=m.build_rectangular_roads(roads)
 assert result['union'].geom_type=='Polygon' and all(len(g.exterior.coords)==5 for g in result['rectangles'])
 assert all(len(g.exterior.coords)==5 for g in result['rectangles']) and result['round_buffers_used'] is False


def test_reviewed_road_nodes_are_bounded_and_propagated_to_shared_junction():
 fs=[dict(geometry=mapping(LineString([(0,0),(10,0),(20,0)])),properties={'osm_id':'a','highway':'residential'}),dict(geometry=mapping(LineString([(10,0),(10,10)])),properties={'osm_id':'b','highway':'residential'})];before=deepcopy(fs)
 review={'max_offset_m':5,'node_updates':[{'osm_id':'a','vertex_index':1,'offset_xy_m':[0,2],'evidence':'Esri reference crop'}]}
 result=m.review_osm_axes(fs,review)
 assert list(shape(result['features'][0]['geometry']).coords)[1]==(10,2)
 assert list(shape(result['features'][1]['geometry']).coords)[0]==(10,2)
 assert result['ledger'][0]['shared_feature_count']==2 and fs==before
 review['node_updates'][0]['offset_xy_m']=[0,6]
 with pytest.raises(ValueError,match='OFFSET_BOUND'):m.review_osm_axes(fs,review)


def test_flat_road_band_does_not_extend_past_a_dead_end():
 fs=[dict(geometry=mapping(LineString([(0,0),(20,0)])),properties={'highway':'residential'})]
 r=m.build_rectangular_roads(fs,{'flat_ends':True})
 assert r['union'].bounds[0]==0 and r['union'].bounds[2]==20
 assert r['ledger'][0]['end_cap']=='FLAT_REVIEWED_AXIS'


def test_joint_frontage_fit_preserves_the_whole_road_instead_of_cutting_it():
 fs=[feature('a',box(0,0,10,10),Point(7,5),Point(8,5))]
 road=m.build_rectangular_roads([dict(geometry=mapping(LineString([(0,-10),(0,20)])),properties={'highway':'residential'})],{'flat_ends':True})
 fitted=m.fit_joint_road_building_primitives(fs,road)
 assert shape(fitted['features'][0]['geometry']).intersection(road['union']).area<1e-6
 assert fitted['road_geometry_clipped_by_buildings'] is False
 assert shape(fitted['features'][0]['geometry']).covers(Point(7,5))
 assert fitted['road_conflicts']==[]


def test_joint_fit_does_not_hide_an_immutable_anchor_in_a_road():
 fs=[feature('a',box(0,0,10,10),Point(0,5),Point(8,5))]
 road=m.build_rectangular_roads([dict(geometry=mapping(LineString([(0,-10),(0,20)])),properties={'highway':'residential'})],{'flat_ends':True})
 r=m.fit_joint_road_building_primitives(fs,road)
 assert r['road_conflicts'] and r['road_geometry_clipped_by_buildings'] is False


def test_static_facade_only_bounds_research_width_and_does_not_erase_a_way():
 fs=[dict(geometry=mapping(LineString([(0,0),(20,0)])),properties={'highway':'residential','osm_id':'a'})]
 r=m.build_rectangular_roads(fs,{'flat_ends':True},static_obstacles=[box(0,2.3,20,6)])
 assert 4<=r['ledger'][0]['width_m']<5 and r['union'].bounds[2]==20
 assert r['union'].intersection(box(0,2.3,20,6)).area==0
 fs[0]['properties']['width']='6'
 explicit=m.build_rectangular_roads(fs,{'flat_ends':True},static_obstacles=[box(0,2.3,20,6)])
 assert explicit['ledger'][0]['width_m']==6.5


def test_road_review_sources_must_match_hash_before_fitting(tmp_path):
 import hashlib,json
 source=tmp_path/'source';source.mkdir();out=tmp_path/'out'
 for name in ('design-surfaces.json','admission.json','roads.json'):(source/name).write_text('{}','utf8')
 ref=source/'image.tif';ref.write_bytes(b'reference')
 request=dict(project_id='Plan',accepted_research_assumptions=True,input_directory=str(source),output_directory=str(out),osm_roads_file=str(source/'roads.json'),primary_image_file=str(ref),road_reference_review=dict(provider='Esri',source_refs=[dict(path=str(ref),sha256='0'*64,provider='Esri'),dict(path=str(source/'roads.json'),sha256=hashlib.sha256((source/'roads.json').read_bytes()).hexdigest(),provider='OSM')]))
 with pytest.raises(ValueError,match='SOURCE_SHA256'):m.run_request(request)
 assert not out.exists()


@pytest.mark.parametrize('kind',['missing_sources','other_osm','implicit_provider','missing_primary_image','different_primary_image'])
def test_joint_review_cannot_use_missing_or_unrelated_evidence(tmp_path,kind):
 import json,hashlib
 source=tmp_path/'source';source.mkdir();out=tmp_path/'out'
 for name in ('design-surfaces.json','admission.json','roads.json','older-roads.json'):(source/name).write_text('{}' if name!='older-roads.json' else '{"old":true}','utf8')
 image=source/'image.tif';image.write_bytes(b'image')
 ref=lambda p,provider:dict(path=str(p),provider=provider,sha256=hashlib.sha256(p.read_bytes()).hexdigest())
 review=dict(provider='Esri',source_refs=[ref(image,'Esri'),ref(source/'roads.json','OSM')])
 if kind=='missing_sources':review.pop('source_refs')
 if kind=='other_osm':review['source_refs'][1]=ref(source/'older-roads.json','OSM')
 if kind=='implicit_provider':review.pop('provider')
 request=dict(project_id='Plan',accepted_research_assumptions=True,input_directory=str(source),output_directory=str(out),osm_roads_file=str(source/'roads.json'),primary_image_file=str(image),road_reference_review=review)
 if kind=='missing_primary_image':request.pop('primary_image_file')
 if kind=='different_primary_image':
  other=source/'other.tif';other.write_bytes(b'other-image');request['primary_image_file']=str(other)
 with pytest.raises(ValueError,match='ROAD_REVIEW_'):m.run_request(request)
 assert not out.exists()

def test_primitive_faces_do_not_fill_protected_courtyard_core():
 fs=[feature('a',box(0,0,10,10),Point(2,2),Point(3,2)),feature('b',box(12,0,22,10),Point(20,2),Point(19,2))]
 core=box(8,5,14,12);result=m.fit_owner_primitives(fs,protected_open=[core])
 assert all(shape(f['geometry']).intersection(core).area<1e-6 for f in result['features'])


def test_general_polygon_preserves_an_evidenced_l_shaped_notch():
 roof=Polygon([(0,0),(10,0),(10,4),(4,4),(4,10),(0,10)])
 src=[feature('a',roof,Point(2,2),Point(2,8))]
 current=deepcopy(src);current[0]['geometry']=mapping(box(0,0,10,10))
 result=m.preserve_reference_polygon_shapes(current,src)
 g=shape(result['features'][0]['geometry'])
 assert g.geom_type=='Polygon' and not g.covers(Point(8,8)) and g.covers(Point(2,8))
 assert g.convex_hull.area-g.area>5 and len(g.exterior.coords)>5
 assert result['ledger'][0]['fixed_points_moved'] is False


def test_general_polygon_does_not_cut_out_a_required_pbo_or_shared_wall():
 roof=Polygon([(0,0),(10,0),(10,4),(4,4),(4,10),(0,10)])
 src=[feature('a',roof,Point(2,2),Point(8,8)),feature('b',box(10,0,20,10),Point(15,5),Point(16,5))]
 current=deepcopy(src);current[0]['geometry']=mapping(box(0,0,10,10))
 r=m.preserve_reference_polygon_shapes(current,src);ga,gb=[shape(f['geometry']) for f in r['features']]
 assert ga.covers(Point(8,8)) and ga.boundary.intersection(gb.boundary).length==10


def test_general_polygon_preserves_evidenced_interior_courtyard():
 roof=Polygon([(0,0),(20,0),(20,20),(0,20)],holes=[[(7,7),(13,7),(13,13),(7,13)]])
 src=[feature('a',roof,Point(2,2),Point(18,18))];current=deepcopy(src);current[0]['geometry']=mapping(box(0,0,20,20))
 r=m.preserve_reference_polygon_shapes(current,src);g=shape(r['features'][0]['geometry'])
 assert len(g.interiors)==1 and not g.covers(Point(10,10)) and g.covers(Point(18,18))


def test_external_source_recess_is_not_promoted_to_an_invented_inner_courtyard():
 roof=Polygon([(543901.339,3676229.59),(543894.097,3676236.449),(543897.112,3676239.603),(543895.302,3676241.318),(543902.624,3676248.976),(543903.982,3676247.69),(543906.567,3676250.393),(543914.261,3676243.105)])
 src=[feature('a',roof,Point(543906.6752290161,3676234.976419455),Point(543900.0203943443,3676235.5898438413))]
 src[0]['properties']['source_pbos'].append(dict(CODE='p2',geometry=mapping(Point(543902.3828453937,3676232.945872081))))
 current=deepcopy(src);current[0]['geometry']=mapping(Polygon([(543902.8558876289,3676230.678811936),(543915.2003906269,3676243.687203852),(543906.4931997934,3676251.9500194285),(543894.1486967953,3676238.9416275127)]))
 # A tiny numerical/shape gap must not turn an exterior notch into a new hole.
 r=m.preserve_reference_polygon_shapes(current,src)
 assert len(shape(r['features'][0]['geometry']).interiors)==0


def test_general_polygon_cannot_open_a_recess_across_a_fixed_indoor_bend():
 roof=Polygon([(0,0),(10,0),(10,4),(4,4),(4,10),(0,10)])
 src=[feature('a',roof,Point(2,2),Point(2,8))]
 line=LineString([(2,2),(8,2),(8,8),(2,8)])
 src[0]['properties']['source_building_contract']['riser_geometries']=[mapping(line)]
 current=deepcopy(src);current[0]['geometry']=mapping(box(0,0,10,10))
 r=m.preserve_reference_polygon_shapes(current,src)
 assert shape(r['features'][0]['geometry']).covers(line)
 assert any(d['reason']=='FIXED_INDOOR_OR_EXISTING_TERMINAL_SEGMENT_WOULD_BE_REMOVED' for d in r['ledger'][0]['decisions'])


def test_general_polygon_protects_only_the_already_inside_part_of_terminal_cable():
 roof=Polygon([(0,0),(10,0),(10,4),(4,4),(4,10),(0,10)])
 src=[feature('a',roof,Point(2,2),Point(2,8))]
 line=LineString([(-5,8),(8,8)])
 src[0]['properties']['source_owned_terminal_cables']=[dict(geometry=mapping(line),crs='EPSG:32629')]
 current=deepcopy(src);current[0]['geometry']=mapping(box(0,0,10,10))
 r=m.preserve_reference_polygon_shapes(current,src);g=shape(r['features'][0]['geometry'])
 assert g.covers(line.intersection(box(0,0,10,10))) and not g.covers(Point(-5,8))


def test_reviewed_neighbor_join_is_not_limited_to_the_same_row():
 src=[feature('a',box(0,0,10,10),Point(3,5),Point(4,5)),feature('b',box(10,0,20,10),Point(17,5),Point(16,5))]
 current=deepcopy(src);current[0]['geometry']=mapping(box(0,0,9,10));current[1]['geometry']=mapping(box(11,0,20,10));current[0]['properties']['row']='north';current[1]['properties']['row']='side'
 reviews=[dict(owners=['a','b'],evidence='Esri and touching source outlines',review_status='IMAGE_SUPPORTED_RESEARCH')]
 r=m.apply_reviewed_building_contacts(current,src,reviews)
 a,b=[shape(f['geometry']) for f in r['features']]
 assert a.boundary.intersection(b.boundary).length>9.9 and a.intersection(b).area<1e-6
 assert r['ledger'][0]['status']=='APPLIED' and len(r['features'])==2


def test_close_faces_without_source_contact_are_not_automatically_joined():
 src=[feature('a',box(0,0,10,10),Point(3,5),Point(4,5)),feature('b',box(12,0,22,10),Point(17,5),Point(16,5))];before=deepcopy(src)
 r=m.apply_reviewed_building_contacts(src,src,[dict(owners=['a','b'],evidence='near',review_status='IMAGE_SUPPORTED_RESEARCH')])
 assert r['features']==before and r['ledger'][0]['reason']=='SOURCE_CONTACT_NOT_ESTABLISHED'


def test_neighbor_repair_cannot_occupy_a_road_or_a_third_building():
 src=[feature('a',box(0,0,10,10),Point(3,5),Point(4,5)),feature('b',box(10,0,20,10),Point(17,5),Point(16,5))];current=deepcopy(src);current[0]['geometry']=mapping(box(0,0,9,10));current[1]['geometry']=mapping(box(11,0,20,10))
 review=[dict(owners=['a','b'],evidence='Esri',review_status='IMAGE_SUPPORTED_RESEARCH')]
 r=m.apply_reviewed_building_contacts(current,src,review,hard_exclusions=[box(9.5,0,10.5,10)])
 assert r['features']==current and r['ledger'][0]['status']=='REVIEW_REQUIRED'


def test_neighbor_repair_cannot_capture_a_fixed_site_in_the_gap():
 src=[feature('a',box(0,0,10,10),Point(3,5),Point(4,5)),feature('b',box(10,0,20,10),Point(17,5),Point(16,5))];current=deepcopy(src);current[0]['geometry']=mapping(box(0,0,9,10));current[1]['geometry']=mapping(box(11,0,20,10))
 r=m.apply_reviewed_building_contacts(current,src,[dict(owners=['a','b'],evidence='Esri',review_status='IMAGE_SUPPORTED_RESEARCH')],protected_points=[Point(10,5)])
 assert r['features']==current and 'FIXED_ASSET' in r['ledger'][0]['reason']


def test_neighbor_repair_cannot_cover_a_third_building_without_an_anchor_in_the_bridge():
 src=[feature('a',box(0,0,10,10),Point(3,5),Point(4,5)),feature('b',box(10,0,20,10),Point(17,5),Point(16,5))]
 current=deepcopy(src);current[0]['geometry']=mapping(box(0,0,9,10));current[1]['geometry']=mapping(box(11,0,20,10))
 third=feature('c',box(9.25,1,10.75,9),Point(10,2),Point(10,3));current.append(third);src.append(deepcopy(third))
 r=m.apply_reviewed_building_contacts(current,src,[dict(owners=['a','b'],evidence='Esri',review_status='IMAGE_SUPPORTED_RESEARCH')])
 assert r['features']==current and 'THIRD_BUILDING' in r['ledger'][0]['reason']


def test_contact_reviews_require_the_actual_hashed_building_reference(tmp_path):
 import hashlib,json
 source=tmp_path/'source';source.mkdir();out=tmp_path/'out'
 for name in ('design-surfaces.json','admission.json','roads.json','other-surface.json'):(source/name).write_text('{}','utf8')
 image=source/'image.tif';image.write_bytes(b'image')
 ref=lambda p,provider:dict(path=str(p),provider=provider,sha256=hashlib.sha256(p.read_bytes()).hexdigest())
 review=dict(provider='Esri',source_refs=[ref(image,'Esri'),ref(source/'roads.json','OSM'),ref(source/'other-surface.json','BUILDING_REFERENCE')],building_adjacency_reviews=[dict(owners=['a','b'],review_status='IMAGE_SUPPORTED_RESEARCH',evidence='Esri')])
 request=dict(project_id='Plan',accepted_research_assumptions=True,input_directory=str(source),output_directory=str(out),osm_roads_file=str(source/'roads.json'),primary_image_file=str(image),road_reference_review=review)
 with pytest.raises(ValueError,match='BUILDING_CONTACT_ACTUAL_REFERENCE_SOURCE_REQUIRED'):m.run_request(request)
 assert not out.exists()


def test_source_point_contact_requires_explicit_facade_interpretation():
 src=[feature('a',box(0,0,10,10),Point(3,5),Point(4,5)),feature('b',Polygon([(10,10),(20,0),(20,10)]),Point(17,5),Point(16,5))]
 current=deepcopy(src);current[0]['geometry']=mapping(box(0,0,9,10));current[1]['geometry']=mapping(box(11,0,20,10))
 review=[dict(owners=['a','b'],evidence='source point contact, facade not established',review_status='IMAGE_SUPPORTED_RESEARCH')]
 r=m.apply_reviewed_building_contacts(current,src,review)
 assert r['features']==current and r['ledger'][0]['reason']=='SOURCE_POINT_CONTACT_REQUIRES_FACADE_REVIEW'


def test_repair_cannot_create_an_unreviewed_shared_wall_with_a_third_building():
 src=[feature('a',box(0,0,10,10),Point(3,5),Point(4,5)),feature('b',box(10,0,20,10),Point(17,5),Point(16,5)),feature('c',box(9,11,11,20),Point(10,15),Point(10,16))]
 current=deepcopy(src);current[0]['geometry']=mapping(box(0,0,9,10));current[1]['geometry']=mapping(box(11,0,20,10));current[2]['geometry']=mapping(box(9,10,11,20))
 r=m.apply_reviewed_building_contacts(current,src,[dict(owners=['a','b'],evidence='facade a/b only',review_status='IMAGE_SUPPORTED_RESEARCH')])
 assert r['features']==current and 'UNREVIEWED_THIRD_SHARED_WALL' in r['ledger'][0]['reason']


def test_explicit_local_attachment_repairs_a_corner_without_cutting_either_roof():
 src=[feature('a',box(0,0,10,10),Point(3,5),Point(4,5)),feature('b',box(10,10,20,20),Point(17,15),Point(16,15))]
 current=deepcopy(src);current[0]['geometry']=mapping(box(0,0,9,10));current[1]['geometry']=mapping(box(11,8,20,20))
 review=[dict(owners=['a','b'],evidence='visible short adjacent wall, independent of centroid bearing',review_status='IMAGE_SUPPORTED_RESEARCH',reference_attachment_kind='FACADE_ATTACHMENT',repair_method='LOCAL_FACADE_ATTACHMENT')]
 r=m.apply_reviewed_building_contacts(current,src,review);a,b=[shape(f['geometry']) for f in r['features']]
 assert r['ledger'][0]['status']=='APPLIED' and a.boundary.intersection(b.boundary).length>=1.99
 assert all(shape(old['geometry']).difference(shape(new['geometry'])).area<1e-6 for old,new in zip(current,r['features']))
 assert a.intersection(b).area<1e-6


def test_explicit_local_attachment_still_rejects_roads_and_unbounded_gaps():
 src=[feature('a',box(0,0,10,10),Point(3,5),Point(4,5)),feature('b',box(10,10,20,20),Point(17,15),Point(16,15))]
 current=deepcopy(src);current[0]['geometry']=mapping(box(0,0,9,10));current[1]['geometry']=mapping(box(11,8,20,20))
 review=[dict(owners=['a','b'],evidence='visible short adjacent wall',review_status='IMAGE_SUPPORTED_RESEARCH',reference_attachment_kind='FACADE_ATTACHMENT',repair_method='LOCAL_FACADE_ATTACHMENT')]
 r=m.apply_reviewed_building_contacts(current,src,review,hard_exclusions=[box(9.5,8,10.5,10)])
 assert r['features']==current and r['ledger'][0]['status']=='REVIEW_REQUIRED'


def test_local_attachment_nodes_projected_subsegment_without_removing_old_roofs():
 a=Polygon([(543813.3287314759,3676137.598294064),(543805.2787396881,3676145.2374510327),(543812.1275833254,3676152.400777881),(543811.3281246007,3676153.1578343757),(543819.6739642291,3676161.9525143057),(543821.8137419628,3676161.613717769),(543829.5346555428,3676154.2868443583),(543828.4957277552,3676153.5809733034)])
 b=Polygon([(543802.8873149126,3676160.804885183),(543797.3156204176,3676166.0922258357),(543790.7869685661,3676159.2124622692),(543798.6743594564,3676151.740034011),(543799.7441066355,3676152.856713338),(543801.321264057,3676151.3620827096),(543803.5932512376,3676153.7366313715),(543804.3826798296,3676152.988857641),(543805.1839458582,3676153.826632336),(543806.6041894297,3676152.481827211),(543808.6085693361,3676154.5766023956),(543809.0075293563,3676154.9970185356)])
 left,right,proof=m.join_reviewed_local_facades(a,b,maximum_reference_gap_m=5)
 assert left.geom_type==right.geom_type=='Polygon' and left.boundary.intersection(right.boundary).length>2.8
 assert a.difference(left).area<1e-6 and b.difference(right).area<1e-6


def test_full_reviewed_facade_joins_the_whole_span_without_a_small_neck():
 a=box(0,0,10,10);b=Polygon([(12,0),(22,0),(22,10),(14,10),(14,6),(12,6)])
 paths=[LineString([(10,0),(10,10)]),LineString([(12,0),(12,6),(14,6),(14,10)])]
 left,right,proof=m.join_reviewed_full_facades(a,b,paths)
 common=left.boundary.intersection(right.boundary)
 assert common.length>=9.99 and common.convex_hull.geom_type=='LineString'
 assert a.difference(left).area<1e-6 and b.difference(right).area<1e-6 and left.intersection(right).area<1e-6


def test_full_facade_paths_must_belong_to_current_owner_boundaries():
 with pytest.raises(ValueError,match='NO_LONGER_ON_OWNER_BOUNDARY'):
  m.join_reviewed_full_facades(box(0,0,10,10),box(12,0,22,10),[LineString([(9,0),(9,10)]),LineString([(12,0),(12,10)])])


def test_full_facade_repair_still_preserves_a_protected_courtyard():
 src=[feature('a',box(0,0,10,10),Point(3,5),Point(4,5)),feature('b',box(10,0,20,10),Point(17,5),Point(16,5))]
 current=deepcopy(src);current[0]['geometry']=mapping(box(0,0,9,10));current[1]['geometry']=mapping(box(11,0,20,10))
 review=[dict(owners=['a','b'],evidence='full facade research interpretation',review_status='IMAGE_SUPPORTED_RESEARCH',reference_attachment_kind='FACADE_ATTACHMENT',repair_method='FULL_REVIEWED_FACADE_ATTACHMENT',reference_facade_paths=[mapping(LineString([(9,0),(9,10)])),mapping(LineString([(11,0),(11,10)]))])]
 r=m.apply_reviewed_building_contacts(current,src,review,hard_exclusions=[box(9.5,4,10.5,6)])
 assert r['features']==current and r['ledger'][0]['status']=='REVIEW_REQUIRED'


def test_full_facade_honors_the_configured_reference_gap_bound():
 with pytest.raises(ValueError,match='REFERENCE_GAP_TOO_LARGE'):
  m.join_reviewed_full_facades(box(0,0,10,10),box(12,0,22,10),[LineString([(10,0),(10,10)]),LineString([(12,0),(12,10)])],maximum_reference_gap_m=1)

def test_large_projected_b_pair_common_line_is_noded():
    from shapely.affinity import translate,rotate
    angle=140.2440362867
    fs=[feature('JAD-MAR-BAT-0008',box(0,0,10,10),Point(3,5),Point(8,5)),feature('JAD-MAR-BAT-0009',box(10,0,20,10),Point(17,5),Point(14,5))]
    for f in fs:
        for container,key in [(f,'geometry'),(f['properties'],'latest_roof_reference_geometry'),(f['properties']['fixed_owner_reference'],'analysis_geometry')]+[(p,'geometry') for p in f['properties']['source_pbos']]:
            container[key]=mapping(translate(rotate(shape(container[key]),angle,origin=(0,0)),543900,3676200))
    result=m.fit_owner_primitives(fs,b_frontage_degrees=angle)
    a,b=[shape(f['geometry']) for f in result['features']]
    assert a.boundary.intersection(b.boundary).length>5



def test_prior_shared_facade_is_not_replaced_with_artificial_open_gap():
    a=Polygon([(0,0),(10,0),(10,10),(8,10),(8,4),(0,4)])
    b=box(10,0,18,10)
    fs=[feature('a',a,Point(5,2),Point(6,2)),feature('b',b,Point(14,5),Point(15,5))]
    result=m.fit_owner_primitives(fs)
    ga,gb=[shape(f['geometry']) for f in result['features']]
    assert ga.boundary.intersection(gb.boundary).length>3

def test_new_shared_reference_is_candidate_with_fresh_proof_and_cap_three():
    fs=[feature('JAD-MAR-BAT-0001',box(0,0,10,10),Point(3,5),Point(4,5)),feature('JAD-MAR-BAT-0002',box(10,0,20,10),Point(17,5),Point(16,5))]
    refs=[dict(path='immutable-input.json',sha256='a'*64)]
    roofs,cores=m.build_shared_references(fs,'Plan',refs)
    assert len(roofs)==2 and len(cores)==1
    p=cores[0]['properties']
    assert p['maximum_shared_boundary_entries_per_group']==3
    assert p['source_basis']=='USER_AUTHORIZED_SIMPLIFIED_REFERENCE'
    assert p['fresh_portal_admission_required'] and not p['old_portal_proof_reused']
    assert not p['field_verified'] and not p['construction_permission_granted']


def test_intersecting_fixed_owner_anchor_hulls_are_never_waived():
    fs=[feature('a',box(0,0,10,10),Point(2,2),Point(8,8)),feature('b',box(0,0,10,10),Point(2,8),Point(8,2))]
    with pytest.raises(ValueError,match='FIXED_OWNER_ANCHOR_HULLS_INTERSECT'):m.fit_owner_primitives(fs)

@pytest.mark.parametrize('project,expected',[('Plan',True),('EJA02',False)])
def test_shared_entry_defaults_are_project_specific(project,expected):
    assert m.resolve_shared_entry_option({'project_id':project}) is expected


def test_shared_entry_explicit_false_disables_cores_without_public_promotion():
    fs=[feature('JAD-MAR-BAT-0001',box(0,0,10,10),Point(3,5),Point(4,5)),feature('JAD-MAR-BAT-0002',box(10,0,20,10),Point(17,5),Point(16,5))]
    roofs,cores=m.build_shared_references(fs,'Plan',[])
    public=[dict(type='Feature',geometry=mapping(box(30,30,40,40)),properties={})]
    surface=dict(routing_policy={},layers={'routing_surface_candidates':deepcopy(public)});record={}
    enabled=m.resolve_shared_entry_option(dict(project_id='Plan',allow_shared_boundary_entry=False))
    active=m.configure_shared_references(surface,record,roofs,cores,enabled)
    assert active==[] and surface['layers']['shared_boundary_corridors']==[]
    assert surface['routing_policy']['allow_shared_boundary_entry'] is False
    assert record['routing_policy']['allow_shared_boundary_entry'] is False
    assert surface['layers']['routing_surface_candidates']==public
    neutral=surface['layers']['shared_boundary_adjacency_reference']
    assert len(neutral)==1 and neutral[0]['properties']['geometry_role']=='NEUTRAL_SHARED_BOUNDARY_ADJACENCY'
    assert 'authorization' not in neutral[0]['properties']


@pytest.mark.parametrize('invalid',[0,1,'false',None])
def test_shared_entry_option_requires_actual_boolean(invalid):
    with pytest.raises(ValueError,match='ALLOW_SHARED_BOUNDARY_ENTRY_MUST_BE_BOOL'):
        m.resolve_shared_entry_option(dict(project_id='Plan',allow_shared_boundary_entry=invalid))
