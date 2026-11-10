import importlib.util
from pathlib import Path
import pytest
from shapely.geometry import LineString,Point,Polygon,box,shape

SPEC=importlib.util.spec_from_file_location('boundary_regularization',Path(__file__).with_name('boundary_regularization.py'))
module=importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)

def facts():
    old=LineString([(0,0),(.6,2),(-.5,4),(0,6)])
    left=Polygon([(-4,0),*old.coords,(-4,6),(-4,0)])
    right=Polygon([*reversed(old.coords),(4,0),(4,6),old.coords[-1]])
    return old,{'A':left,'B':right}

def call(old,faces,**kw):
    return module.regularize_shared_boundary(faces,['A','B'],old,authorization='USER_CONFIRMED_STRAIGHT_COMMON_BOUNDARY',source_refs=[{'path':'frozen-source.json','sha256':'a'*64}],max_deviation_m=.7,**kw)

def test_paired_boundary_is_one_exact_straight_line_and_union_is_unchanged():
    old,faces=facts();out=call(old,faces,fixed_points={'A':[Point(-2,3)],'B':[Point(2,3)]})
    a,b=out['faces']['A'],out['faces']['B'];direct=LineString([(0,0),(0,6)])
    assert out['boundary'].equals(direct)
    assert a.boundary.intersection(b.boundary).equals(direct)
    assert a.union(b).symmetric_difference(faces['A'].union(faces['B'])).area<1e-8
    assert a.intersection(b).area<1e-8
    assert out['proof']['public_ground_added_m2']==0
    assert faces['A'].boundary.covers(old)

def test_straightening_does_not_cross_unknown_or_change_fixed_ownership():
    old,faces=facts()
    with pytest.raises(ValueError,match='FIXED_POINT_OWNERSHIP_CHANGED'):
        call(old,faces,fixed_points={'A':[Point(.2,1)]})
    with pytest.raises(ValueError,match='HARD_EXCLUSION'):
        call(old,faces,hard_exclusions=[box(-.1,2.5,.1,3.5)])

def test_explicit_authorization_and_measured_deviation_limit_are_required():
    old,faces=facts()
    with pytest.raises(ValueError,match='DEVIATION'):
        module.regularize_shared_boundary(faces,['A','B'],old,authorization='USER_CONFIRMED_STRAIGHT_COMMON_BOUNDARY',source_refs=[{'path':'x','sha256':'a'*64}],max_deviation_m=.4)
    with pytest.raises(ValueError,match='AUTHORIZATION'):
        module.regularize_shared_boundary(faces,['A','B'],old,authorization='',source_refs=[],max_deviation_m=2)

def test_holes_and_unrelated_real_corners_are_preserved():
    old,faces=facts();outer=faces['A'];faces['A']=Polygon(outer.exterior.coords,holes=[[(-3,2),(-2,2),(-2,3),(-3,3),(-3,2)]])
    out=call(old,faces)
    assert len(out['faces']['A'].interiors)==1
    assert Polygon(out['faces']['A'].interiors[0]).equals(Polygon(faces['A'].interiors[0]))
    assert Point(-4,0).distance(out['faces']['A'].boundary)==0

def test_real_0008_0009_full_three_piece_common_edge_becomes_one_chord():
    old=LineString([(543912.291,3676269.009),(543909.276,3676265.856),(543910.634,3676264.570),(543906.757,3676260.515)])
    left=Polygon([(543896.1566201207,3676260.25360278),(543896.157,3676260.254),(543885.294,3676270.543),(543890.032,3676275.498),(543896.194,3676276.53),(543904.210,3676274.088),*old.coords,(543904.494,3676262.659),(543901.048,3676259.055),(543898.785,3676261.198),(543897.062,3676259.396)])
    right=Polygon([(543909.276,3676265.856),(543912.291,3676269.009),(543927.184,3676256.620),(543914.261,3676243.105),(543904.304,3676252.537),(543909.473,3676257.943),(543906.757,3676260.515),(543910.634,3676264.570)])
    out=module.regularize_shared_boundary({'0008':left,'0009':right},['0008','0009'],old,authorization='USER_CONFIRMED_STRAIGHT_COMMON_BOUNDARY',source_refs=[{'path':'frozen-source','sha256':'a'*64}],max_deviation_m=1.04)
    assert out['boundary'].length==pytest.approx(10.137711378755517)
    assert out['proof']['max_deviation_m']==pytest.approx(1.03483593185)
    assert out['faces']['0008'].boundary.intersection(out['faces']['0009'].boundary).equals(out['boundary'])

def staircase():
    xy=[(0,0),(4,0)]
    for i in range(8):xy.extend([(4+i*.5,(i+1)*.5),(4+(i+1)*.5,(i+1)*.5)])
    return Polygon([*xy,(0,4),(0,0)],holes=[[(1,1),(2,1),(2,2),(1,2),(1,1)]])

def test_generic_half_metre_staircase_keeps_hole_true_corners_and_required_source():
    face=staircase();out=module.regularize_uncertain_faces({'A':face},max_deviation_m=.5,source_refs=[{'path':'image','sha256':'a'*64}],required_faces={'A':box(.1,.1,3,.9)},fixed_points={'A':[Point(1,.5)]})
    new=out['faces']['A']
    assert len(new.exterior.coords)<len(face.exterior.coords)
    assert face.boundary.hausdorff_distance(new.boundary)<=.5+1e-8
    assert Polygon(new.interiors[0]).equals(Polygon(face.interiors[0]))
    for xy in [(0,0),(4,0),(8,4),(0,4)]:assert Point(xy).distance(new.boundary)<1e-8
    assert new.covers(box(.1,.1,3,.9))
    assert out['ledger'][0]['status']=='ACCEPTED_RESEARCH_GEOMETRY_CHANGE'
    assert out['ledger'][0]['engineering_roof_tolerance_added_m']==0

def test_generic_rejects_fixed_point_reownership_and_foreign_overlap_without_mutation():
    face=staircase();out=module.regularize_uncertain_faces({'A':face},max_deviation_m=.5,source_refs=[{'path':'image','sha256':'a'*64}],fixed_points={'A':[Point(4.1,.2)]})
    assert out['faces']['A'].equals(face)
    assert out['ledger'][0]['status']=='REJECTED'
    assert out['ledger'][0]['reason']=='FIXED_POINT_OWNERSHIP_CHANGED'

def test_surface_wrapper_repairs_only_reviewed_pair_overlap_then_updates_both_layers_and_core():
    old,faces=facts();from shapely.geometry import mapping
    source=[{'type':'Feature','properties':{'CODE':c},'geometry':mapping(g)} for c,g in faces.items()]
    research=[{'type':'Feature','properties':{'CODE':c},'geometry':mapping(g.union(box(-.2,2,.2,3))) if c=='A' else mapping(g)} for c,g in faces.items()]
    surface={'layers':{'buildings':research,'shared_boundary_source_roofs':source,'shared_boundary_corridors':[{'type':'Feature','properties':{'id':'pair:0','CODE':'pair:0','owners':['A','B'],'group_id':'G1','shared_wall_geometry':mapping(old),'source_refs':[{'path':'old','sha256':'b'*64}]},'geometry':mapping(old)}],'routing_surface_candidates':[]},'fixed_assets':{'SITE':[1,2,3]},'routing_policy':{'roof_tolerance_m':0},'surface_admission_status':'ADMITTED_RESEARCH','source_authorized_shared_boundary_registry':{'source_candidate_count':1,'source_reference_buildings':source}}
    request={'source_refs':[{'path':'source','sha256':'a'*64}],'explicit_shared_boundaries':[{'owners':['A','B'],'old_coordinates':list(old.coords),'max_deviation_m':.7,'authorization':'USER_CONFIRMED_STRAIGHT_COMMON_BOUNDARY'}],'generic':{'enabled':False}}
    out=module.regularize_surface_boundaries(surface,{},request)
    new=out['surface'];chord=LineString([(0,0),(0,6)])
    assert new['fixed_assets']==surface['fixed_assets']
    assert new['routing_policy']==surface['routing_policy']
    assert shape(new['layers']['shared_boundary_corridors'][0]['geometry']).equals(chord)
    for key in ['buildings','shared_boundary_source_roofs']:
        a,b=[shape(x['geometry']) for x in new['layers'][key]]
        assert a.boundary.intersection(b.boundary).equals(chord)
    assert new['layers']['routing_surface_candidates']==[]
    assert new['surface_admission_status']=='BOUNDARY_REGULARIZATION_REQUIRES_FRESH_ADMISSION'
    assert new['source_authorized_shared_boundary_registry']['source_reference_buildings']==new['layers']['shared_boundary_source_roofs']

def test_generic_rejects_source_loss_and_unknown_gain():
    face=staircase();kwargs=dict(max_deviation_m=.5,source_refs=[{'path':'image','sha256':'a'*64}])
    # A preserved source-owned piece in the stair lip cannot be shaved away.
    xy=[(0,0),(4,0)]
    for i in range(8):xy.extend([(4+(i+1)*.5,i*.5),(4+(i+1)*.5,(i+1)*.5)])
    lip=Polygon([*xy,(0,4),(0,0)])
    out=module.regularize_uncertain_faces({'A':lip},required_faces={'A':lip},**kwargs)
    assert out['faces']['A'].equals(lip)
    assert out['ledger'][0]['reason']=='SOURCE_OWNERSHIP_FACE_WOULD_BE_CUT'
    out=module.regularize_uncertain_faces({'A':face},hard_exclusions=[box(4.05,.1,4.15,.2)],**kwargs)
    assert out['faces']['A'].equals(face)
    assert out['ledger'][0]['reason']=='UNKNOWN_OR_ROAD_EXCLUSION_GAIN'

def test_generic_does_not_increase_foreign_face_overlap():
    face=staircase();foreign=box(4.05,.1,4.15,.2)
    out=module.regularize_uncertain_faces({'A':face,'B':foreign},max_deviation_m=.5,source_refs=[{'path':'image','sha256':'a'*64}])
    assert out['faces']['A'].equals(face)
    assert out['ledger'][0]['reason']=='FOREIGN_OWNERSHIP_OVERLAP_INCREASE'

def test_pair_overlap_repartition_cannot_silently_change_fixed_point_membership():
    from shapely.geometry import mapping
    old,faces=facts()
    def features(values):return [{'type':'Feature','properties':{'CODE':c},'geometry':mapping(g)} for c,g in values.items()]
    surface={'layers':{'buildings':features({'A':faces['A'].union(box(-.2,2,.2,3)),'B':faces['B']}),'shared_boundary_source_roofs':features(faces),'shared_boundary_corridors':[]}}
    request={'source_refs':[{'path':'source','sha256':'a'*64}],'explicit_shared_boundaries':[{'owners':['A','B'],'old_coordinates':list(old.coords),'max_deviation_m':.7,'authorization':'USER_CONFIRMED_STRAIGHT_COMMON_BOUNDARY'}]}
    with pytest.raises(ValueError,match='FIXED_POINT_OWNERSHIP_CHANGED'):
        module.regularize_surface_boundaries(surface,{'A':{'slots':[{'geometry':mapping(Point(.1,2.99))}]}},request)

def test_only_existing_exact_fixed_endpoint_exception_allows_reviewed_overlap_repartition():
    from shapely.geometry import mapping
    old,faces=facts();target=Point(.1,2.99)
    def features(values):return [{'type':'Feature','properties':{'CODE':c},'geometry':mapping(g)} for c,g in values.items()]
    surface={'layers':{'buildings':features({'A':faces['A'].union(box(-.2,2,.2,3)),'B':faces['B']}),'shared_boundary_source_roofs':features(faces),'shared_boundary_corridors':[{'type':'Feature','properties':{'owners':['A','B'],'id':'pair','shared_wall_geometry':mapping(old)},'geometry':mapping(old)}]},'routing_policy':{'fixed_entry_endpoint_exceptions':[{'owner':'A','foreign_building':'B','target':mapping(target),'max_depth_m':.2,'authorization':'USER_CONFIRMED'}]}}
    request={'source_refs':[{'path':'source','sha256':'a'*64}],'explicit_shared_boundaries':[{'owners':['A','B'],'old_coordinates':list(old.coords),'max_deviation_m':.7,'authorization':'USER_CONFIRMED_STRAIGHT_COMMON_BOUNDARY'}]}
    out=module.regularize_surface_boundaries(surface,{'A':{'slots':[{'geometry':mapping(target)}]}},request)
    assert out['ledger'][0]['fixed_endpoint_exception_membership_changes'][0]['owner']=='A'
    assert out['surface']['routing_policy']==surface['routing_policy']
    surface['routing_policy']['fixed_entry_endpoint_exceptions'][0]['target']=mapping(Point(.1,2.8))
    with pytest.raises(ValueError,match='FIXED_POINT_OWNERSHIP_CHANGED'):
        module.regularize_surface_boundaries(surface,{'A':{'slots':[{'geometry':mapping(target)}]}},request)

def test_perpendicular_full_pair_partition_derives_inner_end_instead_of_old_endpoint():
    old=LineString([(-.5,0),(.6,2),(-.5,4),(0,6)])
    faces={'A':Polygon([(-4,0),*old.coords,(-4,6)]),'B':Polygon([*reversed(old.coords),(4,0),(4,6)])}
    out=module.partition_pair_perpendicular(faces,['A','B'],outer_baseline=LineString([(-4,6),(4,6)]),outer_joint=Point(0,6),owner_anchors={'A':Point(-2,3),'B':Point(2,3)},authorization='USER_CONFIRMED_PERPENDICULAR_COMMON_BOUNDARY',source_refs=[{'path':'image','sha256':'a'*64}])
    assert out['boundary'].equals(LineString([(0,6),(0,0)]))
    assert Point(-.5,0).distance(out['boundary'])>.4
    assert out['faces']['A'].union(out['faces']['B']).equals(faces['A'].union(faces['B']))
    assert out['faces']['A'].boundary.intersection(out['faces']['B'].boundary).equals(out['boundary'])
    assert out['proof']['perpendicular_dot_product']==pytest.approx(0,abs=1e-12)
    assert out['proof']['old_inner_endpoint_fixed'] is False

def test_perpendicular_partition_does_not_guess_outside_or_ambiguous_owner_anchor():
    old,faces=facts();kwargs=dict(outer_baseline=LineString([(-4,6),(4,6)]),outer_joint=Point(0,6),authorization='USER_CONFIRMED_PERPENDICULAR_COMMON_BOUNDARY',source_refs=[{'path':'image','sha256':'a'*64}])
    with pytest.raises(ValueError,match='OWNER_ANCHOR_NOT_UNIQUE'):
        module.partition_pair_perpendicular(faces,['A','B'],owner_anchors={'A':Point(-10,3),'B':Point(2,3)},**kwargs)

def test_perpendicular_partition_reports_insufficient_existing_fixed_endpoint_exception():
    from shapely.geometry import mapping
    old,faces=facts();target=Point(.2,1)
    exception={'authorization':'USER_CONFIRMED','owner':'A','foreign_building':'B','target':mapping(target),'max_depth_m':.3}
    out=module.partition_pair_perpendicular(faces,['A','B'],outer_baseline=LineString([(0,6),(4,4)]),outer_joint=Point(0,6),owner_anchors={'A':Point(-3,3),'B':Point(2,3)},authorization='USER_CONFIRMED_PERPENDICULAR_COMMON_BOUNDARY',source_refs=[{'path':'image','sha256':'a'*64}],fixed_points={'A':[target]},endpoint_exceptions=[exception])
    assert out['eligible_for_admission'] is False
    assert out['blocking'][0]['proposed_foreign_depth_m']>.3
    assert exception['max_depth_m']==.3

def test_perpendicular_partition_preserves_unrelated_detached_visual_parts():
    old,faces=facts();island=box(7,1,7.001,1.001);faces['B']=faces['B'].union(island)
    out=module.partition_pair_perpendicular(faces,['A','B'],outer_baseline=LineString([(-4,6),(4,6)]),outer_joint=Point(0,6),owner_anchors={'A':Point(-2,3),'B':Point(2,3)},authorization='USER_CONFIRMED_PERPENDICULAR_COMMON_BOUNDARY',source_refs=[{'path':'image','sha256':'a'*64}])
    assert out['faces']['B'].covers(island)
    assert out['faces']['A'].union(out['faces']['B']).equals(faces['A'].union(faces['B']))
    assert out['proof']['detached_parts_preserved'] is True

def test_explicit_visual_policy_can_correct_old_interpreted_source_without_making_cad_immutable_universal():
    from shapely.geometry import mapping
    xy=[(0,0),(4,0)]
    for i in range(8):xy.extend([(4+(i+1)*.5,i*.5),(4+(i+1)*.5,(i+1)*.5)])
    face=Polygon([*xy,(0,4),(0,0)])
    def surface(role):
        return {'layers':{'buildings':[{'type':'Feature','properties':{'CODE':'A'},'geometry':mapping(face)}],'shared_boundary_source_roofs':[{'type':'Feature','properties':{'CODE':'A','geometry_role':role},'geometry':mapping(face)}],'shared_boundary_corridors':[]}}
    config={'source_refs':[{'path':'image','sha256':'a'*64}],'visual_reference_policy':'USER_AUTHORIZED_UNCERTAIN_VISUAL_REFERENCE_REGULARIZATION','generic':{'enabled':True,'max_deviation_m':.5}}
    out=module.regularize_surface_boundaries(surface('SOURCE_REVISED_OWNERSHIP_ROOF_REFERENCE_NOT_GROUND_WALL'),{},config)
    assert not shape(out['surface']['layers']['shared_boundary_source_roofs'][0]['geometry']).equals(face)
    assert not shape(out['surface']['layers']['buildings'][0]['geometry']).equals(face)
    assert out['surface']['routing_policy'] if 'routing_policy' in out['surface'] else True
    locked=module.regularize_surface_boundaries(surface('CAD_SURVEYED_FOOTPRINT'),{},config)
    assert shape(locked['surface']['layers']['shared_boundary_source_roofs'][0]['geometry']).equals(face)
    assert shape(locked['surface']['layers']['buildings'][0]['geometry']).covers(face)

def test_surface_wrapper_uses_explicit_perpendicular_method_without_old_inner_endpoint():
    from shapely.geometry import mapping
    old=LineString([(-.5,0),(.6,2),(-.5,4),(0,6)])
    faces={'A':Polygon([(-4,0),*old.coords,(-4,6)]),'B':Polygon([*reversed(old.coords),(4,0),(4,6)])}
    features=[{'type':'Feature','properties':{'CODE':c},'geometry':mapping(g)} for c,g in faces.items()]
    surface={'layers':{'buildings':features,'shared_boundary_source_roofs':features,'shared_boundary_corridors':[{'type':'Feature','properties':{'owners':['A','B'],'id':'pair','shared_wall_geometry':mapping(old)},'geometry':mapping(old)}]}}
    request={'source_refs':[{'path':'image','sha256':'a'*64}],'explicit_shared_boundaries':[{'method':'PERPENDICULAR_OUTER_FRONTAGE','authorization':'USER_CONFIRMED_PERPENDICULAR_COMMON_BOUNDARY','owners':['A','B'],'outer_baseline_coordinates':[[-4,6],[4,6]],'outer_joint':[0,6],'owner_anchors':{'A':[-2,3],'B':[2,3]}}]}
    out=module.regularize_surface_boundaries(surface,{},request)
    assert shape(out['surface']['layers']['shared_boundary_corridors'][0]['geometry']).equals(LineString([(0,6),(0,0)]))
    assert not out['blocking_reasons']

def test_perpendicular_visual_reference_follows_entire_corrected_research_pair_width():
    from shapely.geometry import mapping
    old,faces=facts();research={'A':faces['A'].union(box(-4,-2,0,0)),'B':faces['B'].union(box(0,-2,4,0))}
    def features(values):return [{'type':'Feature','properties':{'CODE':c,'geometry_role':'SOURCE_REVISED_OWNERSHIP_ROOF_REFERENCE_NOT_GROUND_WALL'},'geometry':mapping(g)} for c,g in values.items()]
    surface={'layers':{'buildings':features(research),'shared_boundary_source_roofs':features(faces),'shared_boundary_corridors':[{'type':'Feature','properties':{'owners':['A','B'],'id':'pair','shared_wall_geometry':mapping(old)},'geometry':mapping(old)}]}}
    request={'source_refs':[{'path':'image','sha256':'a'*64}],'explicit_shared_boundaries':[{'method':'PERPENDICULAR_OUTER_FRONTAGE','partition_geometry_basis':'CURRENT_RESEARCH_PAIR_UNION','authorization':'USER_CONFIRMED_PERPENDICULAR_COMMON_BOUNDARY','owners':['A','B'],'outer_baseline_coordinates':[[-4,6],[4,6]],'outer_joint':[0,6],'owner_anchors':{'A':[-2,3],'B':[2,3]}}]}
    out=module.regularize_surface_boundaries(surface,{},request)
    assert shape(out['surface']['layers']['shared_boundary_corridors'][0]['geometry']).equals(LineString([(0,6),(0,-2)]))
    assert out['ledger'][0]['partition_geometry_basis']=='CURRENT_RESEARCH_PAIR_UNION'
    for source,roof in zip(out['surface']['layers']['shared_boundary_source_roofs'],out['surface']['layers']['buildings']):assert shape(source['geometry']).equals(shape(roof['geometry']))

def test_disabled_cli_still_runs_real_fresh_admission_without_mutating_input(tmp_path):
    import json,hashlib
    from shapely.geometry import mapping
    ref={'provider':'TEST_FROZEN_IMAGE','path':'frozen-image','sha256':'a'*64}
    def feature(code,geom,role,**kw):return {'type':'Feature','properties':{'CODE':code,'geometry_role':role,'review_status':'ACCEPTED_RESEARCH','ground_reference_status':'INTERPRETED_NOT_SURVEYED','source_refs':[ref],**kw},'geometry':mapping(geom)}
    roof=feature('A',box(0,0,2,2),'CONSERVATIVE_RESEARCH_AVOIDANCE_ENVELOPE',authorization='USER_ACCEPTED_RESEARCH_ASSUMPTION',ground_uncertainty='Image interpretation',reason='Reviewed ownership envelope',source_point_moved=False)
    scope=feature('scope',box(-5,-5,5,5),'DESIGN_SCOPE');ground=feature('ground',box(-5,-5,5,5),'GROUND_SURFACE');road=feature('road',box(-5,-5,-4,5),'ROAD_AREA')
    old_ground=feature('old-ground',box(-5,-5,0,5),'GROUND_SURFACE')
    record={'crs':'EPSG:32629','layers':{'design_scope':[feature('old-scope',box(-5,-5,0,5),'DESIGN_SCOPE')],'building_ownership_envelopes':[roof],'routing_surface_candidates':[old_ground],'roads_ground_research':[road],'unknown_ground':[feature('old-now-resolved',box(3,0,4,1),'UNKNOWN_GROUND')]}}
    source={'type':'Feature','properties':{'CODE':'A','geometry_role':'SOURCE_REVISED_OWNERSHIP_ROOF_REFERENCE_NOT_GROUND_WALL'},'geometry':mapping(box(0,0,2,2))}
    surface={'crs':'EPSG:32629','layers':{'buildings':[roof],'roads':[road],'design_scope':[scope],'routing_surface_candidates':[ground],'shared_boundary_source_roofs':[source],'shared_boundary_corridors':[],'unknown_ground':[{'type':'Feature','properties':{'CODE':'V3_UNRESOLVED_UNCLASSIFIED_GROUND'},'geometry':{'type':'GeometryCollection','geometries':[]}}]},'routing_policy':{'building_boundary_tolerance_m':0,'road_boundary_tolerance_m':1},'surface_admission_status':'ADMITTED_RESEARCH'}
    fixed=[{'layer':'IMB','properties':{'CODE':'A'},'crs':'EPSG:32629','geometry':mapping(Point(1,1))}]
    inp=tmp_path/'reviewed';inp.mkdir();out=tmp_path/'prepared';bfile=tmp_path/'buildings.json'
    for name,data in [('record.json',record),('design-surfaces.json',surface),('admission.json',{'fixed_assets':fixed,'status':'ADMITTED_RESEARCH','provenance':[]})]:(inp/name).write_text(json.dumps(data),'utf8')
    (inp/'review_research_assumptions.html').write_text('upstream review','utf8')
    (inp/'old-proof.json').write_text('{"status":"PASS"}','utf8')
    bfile.write_text(json.dumps({'A':{'slots':[{'geometry':mapping(Point(1,1))}]}}),'utf8');before=hashlib.sha256((inp/'design-surfaces.json').read_bytes()).hexdigest()
    receipt=module.run_boundary_request({'project_id':'tiny','input_directory':str(inp),'output_directory':str(out),'buildings_file':str(bfile),'boundary_regularization_config':{'enabled':False}})
    assert receipt['status']=='NO_OP_REVALIDATED'
    admission=json.loads((out/'admission.json').read_text('utf8'))
    assert admission['status']=='ADMITTED_RESEARCH'
    assert admission['fixed_assets']==json.loads((inp/'admission.json').read_text('utf8'))['fixed_assets']
    assert (out/'boundary-regularization-ledger.json').exists()
    assert hashlib.sha256((inp/'design-surfaces.json').read_bytes()).hexdigest()==before
    assert admission['boundary_regularization_receipt']['historical_admission_reused'] is False
    fresh=json.loads((out/'design-surfaces.json').read_text('utf8'))
    assert fresh['routing_policy']==surface['routing_policy']
    assert shape(fresh['layers']['routing_surface_candidates'][0]['geometry']).intersection(box(0,0,2,2)).area==0
    assert shape(fresh['layers']['routing_surface_candidates'][0]['geometry']).covers(Point(3.5,.5))
    assert shape(fresh['layers']['design_scope'][0]['geometry']).equals(shape(scope['geometry']))
    assert (out/'review_research_assumptions.html').read_text('utf8')=='upstream review'
    (out/'review_research_assumptions.html').write_text('private copy changed','utf8')
    assert (inp/'review_research_assumptions.html').read_text('utf8')=='upstream review'
    assert not (out/'old-proof.json').exists()
