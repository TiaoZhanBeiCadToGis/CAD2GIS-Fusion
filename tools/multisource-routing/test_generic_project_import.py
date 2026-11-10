from copy import deepcopy
import json
from pathlib import Path

import pytest

from pyproj import Transformer
from shapely.geometry import Point, box, mapping, shape
from shapely.ops import transform

import generic_project_import as importer

RUNTIME=Path('C:/Users/ssss/AppData/Roaming/QGIS/QGIS3/profiles/default/python/plugins/fiberweave/engine/cold_runtime')


@pytest.mark.parametrize('policy',[None,'PRESERVE_PENDING_CONTEXT'])
def test_upstream_scope_is_explicit_and_frozen_without_source_changes(tmp_path,policy):
    request=payload(tmp_path);before=deepcopy(request['layers'])
    if policy is not None:request['settings']['source_upstream_policy']=policy
    result=importer.create_project(request,runtime_root=RUNTIME)
    assert result['status']=='READY',result
    expected=policy or 'STRICT_VERIFIED'
    assert importer.read(result['manifest_path'])['config']['source_upstream_policy']==expected
    assert importer.read(result['input_path'])['settings']['source_upstream_policy']==expected
    assert request['layers']==before


def test_unknown_upstream_scope_cannot_disable_checks(tmp_path):
    request=payload(tmp_path);request['settings']['source_upstream_policy']='SKIP_ALL_VALIDATION'
    result=importer.create_project(request,runtime_root=RUNTIME)
    assert result['status']=='BLOCKED'
    assert 'SOURCE_UPSTREAM_POLICY_INVALID'in result['blocking_issues']


def test_new_upstream_planning_is_frozen_separately_from_source_retention(tmp_path):
    request=payload(tmp_path);request['settings'].update(plan_nro_upstream=True)
    nro=deepcopy(request['layers']['SITE'][0]);nro['properties'].update(CODE='N',TYPE='NRO')
    request['layers']['SITE'].append(nro)
    result=importer.create_project(request,runtime_root=RUNTIME)
    assert result['status']=='READY',result
    assert importer.read(result['manifest_path'])['config']['plan_nro_upstream']is True
    assert importer.read(result['input_path'])['settings']['plan_nro_upstream']is True


def test_new_upstream_without_fixed_nro_is_blocked_before_solver(tmp_path):
    request=payload(tmp_path);request['settings']['plan_nro_upstream']=True
    result=importer.create_project(request,runtime_root=RUNTIME)
    assert result['status']=='BLOCKED'
    assert 'UPSTREAM_FIXED_NRO_REQUIRED'in result['blocking_issues']


def test_new_import_defaults_to_closed_regions_but_legacy_snapshot_default_is_unchanged(tmp_path):
    assert importer.service_zone_policy({})=='OWNED_ASSET_FOOTPRINT'
    result=importer.create_project(payload(tmp_path),runtime_root=RUNTIME)
    assert result['status']=='READY'
    assert importer.read(result['input_path'])['settings']['service_zone_policy']=='CONTIGUOUS_CLOSED_REGION'
    assert importer.read(result['manifest_path'])['config']['service_zone_policy']=='CONTIGUOUS_CLOSED_REGION'


def test_unknown_service_region_policy_is_blocked(tmp_path):
    request=payload(tmp_path);request['settings']['service_zone_policy']='SKIP_REGION_CHECKS'
    result=importer.create_project(request,runtime_root=RUNTIME)
    assert result['status']=='BLOCKED'and'SERVICE_ZONE_POLICY_INVALID'in result['blocking_issues']


def payload(tmp_path,n=3,roots=1):
    metric='EPSG:32748';tf=Transformer.from_crs(metric,4326,always_xy=True).transform
    def point(x,y,**props):return dict(geometry=mapping(transform(tf,Point(500000+x,9200000+y))),properties=props)
    layers={name:[]for name in importer.LAYERS};faces=[];bindings=[]
    for i in range(roots):layers['SITE'].append(point(-12,i*45,CODE='PM'+str(i+1),TYPE='PM'))
    for i in range(n):
        x=20+i*16;y=20
        layers['IMB'].append(point(x+4,y+4,CODE='B'+str(i+1),NB_LOC_TOT=5+i))
        layers['BOITE'].append(point(x+1,y+1,CODE='P'+str(i+1),TYPE='PBO',CAPACITE=12,MODE_POSE='IMMEUBLE'))
        faces.append(dict(geometry=mapping(box(500000+x,9200000+y,500000+x+8,9200000+y+8)),properties=dict(CODE='B'+str(i+1))))
        bindings.append(dict(imb_code='B'+str(i+1),pbo_code='P'+str(i+1),pm_code='PM'+str(i%roots+1),is_entry=True))
    return dict(project_id='Arbitrary_Campus_09',name='新项目',output_directory=str(tmp_path/'project'),crs='EPSG:4326',
        metric_crs=metric,layers=layers,surfaces=dict(crs=metric,layers=dict(buildings=faces,
        roads=[dict(geometry=mapping(box(499995,9199995,500005,9200060)),properties={'CODE':'R'})],
        design_scope=[dict(geometry=mapping(box(499975,9199980,500100+n*16,9200080)),properties={'CODE':'SCOPE'})])),
        service_bindings=bindings,groups=[],settings=dict(confirmed_inputs=True,allow_generated_indoor_plan=True,currency='MAD'))


def test_explicit_shared_boundary_geometry_and_evidence_survive_generic_import(tmp_path):
    from shapely.geometry import LineString
    request=payload(tmp_path,n=2);request['settings']['allow_shared_boundary_entry']=True
    roof=deepcopy(request['surfaces']['layers']['buildings'][0])
    roof['properties']['source_refs']=[dict(path='C:/survey/source.json',sha256='a'*64)]
    corridor=dict(geometry=mapping(LineString([(500028,9200020),(500028,9200028)])),
        properties=dict(id='SEAM-1',owners=['B1','B2'],group_id='G',authorization='USER_CONFIRMED_SHARED_BOUNDARY',
            source_refs=[dict(path='C:/survey/source.json',sha256='a'*64)]))
    request['surfaces']['layers'].update(shared_boundary_source_roofs=[roof],shared_boundary_corridors=[corridor])
    result=importer.create_project(request,runtime_root=RUNTIME)
    assert result['status']=='READY',result
    surfaces=importer.read(result['input_path'])['surfaces']
    assert surfaces['layers']['shared_boundary_corridors']==json.loads(json.dumps([corridor]))
    assert surfaces['layers']['shared_boundary_source_roofs']==json.loads(json.dumps([roof]))
    # Preservation is not admission of the intentionally unmatched B2 seam.
    assert surfaces['routing_policy']['allow_shared_boundary_entry'] is True
    assert surfaces['routing_policy']['maximum_shared_boundary_entries_per_group']==2


def test_shared_entry_count_scope_derives_visible_openings_without_changing_ground(tmp_path):
    request=payload(tmp_path,n=2);request['groups']=[dict(id='G',buildings=['B1','B2'],maximum_entries=2,entry_count_scope='SHARED_NONOPENING')]
    result=importer.create_project(request,runtime_root=RUNTIME);assert result['status']=='READY',result
    output=importer.read(result['input_path']);group=output['groups'][0]
    assert group['unrestricted_openings']
    assert group['unrestricted_openings_derivation']['physical_ground_unchanged'] is True
    assert group['unrestricted_openings_derivation']['counting_inset_m']==.002
    assert 'unrestricted_openings'not in request['groups'][0]


def test_explicit_group_opening_uses_its_declared_frame_not_geographic_metres(tmp_path):
    from shapely.geometry import LineString
    request=payload(tmp_path,n=2);line=LineString([(500019,9200020),(500019,9200028)])
    to_source=Transformer.from_crs(request['metric_crs'],4326,always_xy=True).transform
    request['groups']=[dict(id='G',buildings=['B1','B2'],maximum_entries=2,geometry_crs='EPSG:4326',unrestricted_openings=[mapping(transform(to_source,line))])]
    result=importer.create_project(request,runtime_root=RUNTIME);assert result['status']=='READY',result
    output=importer.read(result['input_path'])['groups'][0]
    assert output['geometry_crs']==request['metric_crs']
    assert shape(output['unrestricted_openings'][0]).hausdorff_distance(line)<1e-6


def test_arbitrary_project_and_object_counts_build_frozen_inventory(tmp_path):
    for count in [2,7]:
        request=payload(tmp_path/str(count),count)
        result=importer.create_project(request,runtime_root=RUNTIME)
        assert result['status']=='READY',result
        assert result['inventory']['imb']==count and result['inventory']['pbo']==count
        manifest=json.loads(Path(result['manifest_path']).read_text('utf8'))
        assert manifest['solver_kind']=='GENERIC' and manifest['project_id']=='Arbitrary_Campus_09'
        assert Path(result['report_path']).is_file()


@pytest.mark.parametrize('layer,field',[('BOITE','MODE_POSE'),('CABLE','MODE_POSE'),('INFRASTRUCTURE','TYPE')])
def test_supported_installation_text_is_canonical_with_original_value_preserved(tmp_path,layer,field):
    from shapely.geometry import LineString
    request=payload(tmp_path,n=1)
    if layer!='BOITE':
        start=request['layers']['BOITE'][0]['geometry']['coordinates'];end=request['layers']['IMB'][0]['geometry']['coordinates']
        request['layers'][layer]=[dict(geometry=mapping(LineString([start,end])),properties=dict(CODE='ExistingRoute',**{field:' immeuble '}))]
    else:request['layers'][layer][0]['properties'][field]=' immeuble '
    result=importer.create_project(request,runtime_root=RUNTIME)
    assert result['status']=='READY',result
    normalized=importer.read(result['input_path'])['original'];row=normalized['layers'][layer][0]
    assert row['properties'][field]=='IMMEUBLE'
    event=next(e for e in normalized['field_evidence']if e['layer']==layer and e['code']==row['properties']['CODE']and e['field']==field)
    assert event['source_value']==' immeuble 'and event['basis']=='SOURCE_ENUM_NORMALIZATION'
    raw=importer.read(Path(result['input_path']).parent/'source-request.json')
    assert raw['layers'][layer][0]['properties'][field]==' immeuble '


def test_normalized_mode_preserves_six_metre_source_bend_in_indoor_planning(tmp_path):
    from generic_indoor_design import prepare_indoor_inputs
    from shapely.geometry import LineString
    request=payload(tmp_path,n=1);tf=Transformer.from_crs(request['metric_crs'],4326,always_xy=True).transform
    geom=mapping(transform(tf,LineString([(500021,9200021),(500024,9200021),(500024,9200024)])))
    pbo=request['layers']['BOITE'][0];pbo['properties']['CODE_PTC']='SUPPORT1'
    request['layers']['PTECH']=[dict(geometry=deepcopy(pbo['geometry']),properties=dict(CODE='SUPPORT1',TYPE='IMMEUBLE'))]
    request['layers']['INFRASTRUCTURE']=[dict(geometry=deepcopy(geom),properties=dict(CODE='Carrier1',ORIGINE='SUPPORT1',EXTREMITE='B1',TYPE=' immeuble '))]
    request['layers']['CABLE']=[dict(geometry=deepcopy(geom),properties=dict(CODE='Cable1',ORIGINE='P1',EXTREMITE='B1',CODE_INFRA='Carrier1',MODE_POSE=' immeuble '))]
    result=importer.create_project(request,runtime_root=RUNTIME);assert result['status']=='READY',result
    project=importer.read(result['input_path'])
    planned,audit=prepare_indoor_inputs(project['original'],project['buildings'],project['surfaces'],allow_generated=True)
    assert audit['source_fixed_segment_count']==1 and audit['proposed_segment_count']==0
    assert shape(planned['layers']['CABLE'][0]['geometry']).equals_exact(shape(geom),0)


def test_multiple_pm_requires_explicit_complete_ownership(tmp_path):
    request=payload(tmp_path,4,2);request['service_bindings'][1].pop('pm_code')
    result=importer.create_project(request,runtime_root=RUNTIME)
    assert result['status']=='BLOCKED'
    assert any('PM_ASSIGNMENT' in str(x)for x in result['blocking_issues'])


def test_unused_source_pm_is_explained_before_solver_instead_of_late_failure(tmp_path):
    request=payload(tmp_path,n=2,roots=3)
    result=importer.create_project(request,runtime_root=RUNTIME)
    assert result['status']=='BLOCKED'
    assert 'PM_WITHOUT_ASSIGNED_DEMAND:PM3'in result['blocking_issues']
    assert len(importer.read(result['input_path'])['original']['layers']['SITE'])==3


def test_missing_demands_and_unassigned_pbo_are_not_filled(tmp_path):
    request=payload(tmp_path);request['layers']['IMB'][0]['properties']['NB_LOC_TOT']=None
    request['service_bindings'].pop()
    result=importer.create_project(request,runtime_root=RUNTIME)
    assert result['status']=='BLOCKED'
    issues=str(result['blocking_issues'])
    assert 'DEMAND' in issues and 'PBO' in issues


def test_source_duplicate_and_metric_units_fail_closed(tmp_path):
    request=payload(tmp_path);request['layers']['BOITE'][1]['properties']['CODE']='P1';request['metric_crs']='EPSG:4326'
    result=importer.create_project(request,runtime_root=RUNTIME)
    assert result['status']=='BLOCKED'
    assert 'DUPLICATE' in str(result['blocking_issues']) and 'METRIC' in str(result['blocking_issues'])


def test_no_road_is_explicit_declaration_not_hidden_fallback(tmp_path):
    request=payload(tmp_path);request['surfaces']['layers']['roads']=[]
    result=importer.create_project(request,runtime_root=RUNTIME)
    assert result['status']=='BLOCKED' and 'NO_ROADS' in str(result['blocking_issues'])
    request['output_directory']=str(tmp_path/'declared');request['settings']['no_roads_confirmed']=True
    result=importer.create_project(request,runtime_root=RUNTIME)
    assert result['status']=='READY',result


def test_unknown_ground_stays_excluded_and_raw_inputs_unchanged(tmp_path):
    request=payload(tmp_path);snapshot=deepcopy(request)
    unknown=box(500000,9200050,500020,9200070)
    request['surfaces']['layers']['unknown_ground']=[dict(geometry=mapping(unknown),properties={'CODE':'U'})]
    result=importer.create_project(request,runtime_root=RUNTIME)
    assert result['status']=='READY',result
    data=json.loads(Path(result['input_path']).read_text('utf8'))
    ground=shape(data['surfaces']['layers']['routing_surface_candidates'][0]['geometry'])
    assert ground.intersection(unknown).area==0
    assert request['layers']==snapshot['layers']
    assert data['metric_crs']=='EPSG:32748'


def test_shared_box_is_not_duplicated_into_multiple_fixed_devices(tmp_path):
    request=payload(tmp_path,2);request['service_bindings'][1]['pbo_code']='P1';request['layers']['BOITE'].pop()
    result=importer.create_project(request,runtime_root=RUNTIME)
    assert result['status']=='BLOCKED' and 'SHARED_SERVICE_BOX' in str(result['blocking_issues'])


@pytest.mark.parametrize('catalog', [{}, {'currency': 'EUR', 'cable': {'12': 7.}}])
def test_non_mad_currency_cannot_relabel_default_mad_prices(tmp_path, catalog):
    request=payload(tmp_path)
    request['settings'].update(currency='EUR',price_catalog=catalog)
    result=importer.create_project(request,runtime_root=RUNTIME)
    assert result['status']=='BLOCKED'
    assert 'PRICE_CATALOG_COMPLETE_FOR_CURRENCY:EUR' in str(result['blocking_issues'])
    data=json.loads(Path(result['input_path']).read_text('utf8'))
    assert data['price_catalog']['currency']=='MAD'


def test_complete_explicit_non_mad_catalogue_keeps_supplied_rates(tmp_path):
    request=payload(tmp_path)
    catalog=deepcopy(importer.DEFAULT_PRICES)
    catalog.update(currency='EUR',basis='USER_SUPPLIED_LOCAL_RATE_ASSUMPTIONS')
    for group in ('infrastructure','cable','pbo','ptech'):
        catalog[group]={key:float(index+1)for index,key in enumerate(catalog[group])}
    catalog['pm']=[[256,100.],[512,200.],[1024,300.],[2048,400.]]
    catalog['bpe_per_144']=19.
    request['settings'].update(currency='EUR',price_catalog=catalog)
    result=importer.create_project(request,runtime_root=RUNTIME)
    assert result['status']=='READY',result
    data=json.loads(Path(result['input_path']).read_text('utf8'))
    assert data['price_catalog']==catalog


@pytest.mark.parametrize('missing', ['bpe_per_144','pm','infrastructure-rate','ptech-rate'])
def test_non_mad_catalogue_must_not_inherit_any_default_component(tmp_path, missing):
    request=payload(tmp_path)
    catalog=deepcopy(importer.DEFAULT_PRICES);catalog['currency']='USD'
    if missing=='infrastructure-rate':catalog['infrastructure'].pop('FACADE')
    elif missing=='ptech-rate':catalog['ptech'].pop('CHAMBRE')
    else:catalog.pop(missing)
    request['settings'].update(currency='USD',price_catalog=catalog)
    result=importer.create_project(request,runtime_root=RUNTIME)
    assert result['status']=='BLOCKED'
    assert 'PRICE_CATALOG_COMPLETE_FOR_CURRENCY:USD' in str(result['blocking_issues'])


def test_catalogue_currency_conflict_is_blocked(tmp_path):
    request=payload(tmp_path)
    request['settings'].update(currency='EUR',price_catalog=dict(currency='MAD'))
    result=importer.create_project(request,runtime_root=RUNTIME)
    assert result['status']=='BLOCKED'
    assert 'PRICE_CURRENCY_CONFLICT' in str(result['blocking_issues'])


def test_default_mad_assumptions_and_partial_mad_overrides_remain_available(tmp_path):
    request=payload(tmp_path)
    request['settings']['price_catalog']={'infrastructure':{'SOUTERRAIN':123.}}
    result=importer.create_project(request,runtime_root=RUNTIME)
    assert result['status']=='READY',result
    data=json.loads(Path(result['input_path']).read_text('utf8'))
    assert data['price_catalog']['currency']=='MAD'
    assert data['price_catalog']['infrastructure']['SOUTERRAIN']==123.
    assert data['price_catalog']['infrastructure']['IMMEUBLE']==50.
    assert data['price_catalog']['basis']=='REVIEWED_RESEARCH_ASSUMPTIONS_NOT_LOCAL_MARKET_QUOTE'


@pytest.mark.parametrize('layer,field,mode', [('CABLE','MODE_POSE','AERIEN'),
    ('CABLE','MODE_POSE','AÉRIEN'),('CABLE','MODE_POSE','UNKNOWN_MODE'),
    ('INFRASTRUCTURE','TYPE','AERIEN'),('INFRASTRUCTURE','TYPE','APPUI'),
    ('BOITE','MODE_POSE','AERIEN'),('BOITE','MODE_POSE','APPUI')])
def test_explicit_unsupported_source_installation_is_blocked_without_rewrite(tmp_path,layer,field,mode):
    request=payload(tmp_path)
    if layer=='BOITE':
        request['layers'][layer][0]['properties'][field]=mode
        code='P1'
    else:
        code='ExistingRoute'
        coordinates=[request['layers']['SITE'][0]['geometry']['coordinates'],
                     request['layers']['BOITE'][0]['geometry']['coordinates']]
        request['layers'][layer]=[dict(geometry=dict(type='LineString',coordinates=coordinates),
            properties=dict(CODE=code,**{field:mode}))]
    original=deepcopy(request['layers'])
    result=importer.create_project(request,runtime_root=RUNTIME)
    assert result['status']=='BLOCKED'
    assert f'SOURCE_INSTALLATION_MODE_UNSUPPORTED:{layer}:{code}:{field}:{mode}' in result['blocking_issues']
    data=json.loads(Path(result['input_path']).read_text('utf8'))
    assert data['original']['layers'][layer][0]['properties'][field]==mode
    assert request['layers']==original


def test_missing_optional_source_installation_fields_remain_pending(tmp_path):
    request=payload(tmp_path)
    request['layers']['BOITE'][0]['properties'].pop('MODE_POSE')
    coordinates=[request['layers']['SITE'][0]['geometry']['coordinates'],
                 request['layers']['BOITE'][0]['geometry']['coordinates']]
    for layer in ('CABLE','INFRASTRUCTURE'):
        request['layers'][layer]=[dict(geometry=dict(type='LineString',coordinates=coordinates),
                                     properties=dict(CODE='MissingFields'+layer))]
    result=importer.create_project(request,runtime_root=RUNTIME)
    assert result['status']=='READY',result
    data=json.loads(Path(result['input_path']).read_text('utf8'))
    assert data['original']['layers']['CABLE'][0]['properties']['MODE_POSE'] is None
    assert data['original']['layers']['INFRASTRUCTURE'][0]['properties']['TYPE'] is None
    assert 'SOURCE_INSTALLATION_MODE_PENDING:CABLE:MissingFieldsCABLE:MODE_POSE' in result['warnings']
    assert 'SOURCE_INSTALLATION_MODE_PENDING:INFRASTRUCTURE:MissingFieldsINFRASTRUCTURE:TYPE' in result['warnings']


def test_surface_analysis_crs_matches_metric_geometry_crs(tmp_path):
    request=payload(tmp_path)
    result=importer.create_project(request,runtime_root=RUNTIME)
    assert result['status']=='READY',result
    data=json.loads(Path(result['input_path']).read_text('utf8'))
    assert data['surfaces']['analysis_crs']=='EPSG:32748'
    assert data['surfaces']['analysis_crs']==data['surfaces']['crs']==data['metric_crs']


def test_explicit_relationship_metadata_survives_import_without_mutating_request(tmp_path):
    request=payload(tmp_path)
    request['relationships']=dict(cable_infrastructure=[dict(cable_code='Transport',
        infrastructure_code='ExistingDuct',order=0)],
        source_metadata=dict(review_status='ENGINEER_CONFIRMED',evidence=['source:upstream']))
    before=deepcopy(request)
    result=importer.create_project(request,runtime_root=RUNTIME)
    assert result['status']=='READY',result
    data=json.loads(Path(result['input_path']).read_text('utf8'))
    assert data['original']['relationships']==before['relationships']
    assert request==before


def test_physical_group_can_cross_pm_without_changing_assignments_or_entry_limit(tmp_path):
    request=payload(tmp_path,2,2)
    request['groups']=[dict(id='SHARED_COURT',buildings=['B1','B2'],maximum_entries=2,
                           max_physical_entries=3,unrestricted_openings=[])]
    before=deepcopy(request)
    result=importer.create_project(request,runtime_root=RUNTIME)
    assert result['status']=='READY',result
    data=json.loads(Path(result['input_path']).read_text('utf8'))
    assert data['root_assignments']=={'B1':'PM1','B2':'PM2'}
    assert {code:building['pm_code']for code,building in data['buildings'].items()}=={'B1':'PM1','B2':'PM2'}
    assert data['groups']==before['groups']
    assert data['groups'][0]['maximum_entries']==2
    assert request==before


@pytest.mark.parametrize('surface_crs',['EPSG:32748','EPSG:4326'])
def test_declared_routing_candidates_limit_free_ground_and_keep_source_metadata(tmp_path,surface_crs):
    request=payload(tmp_path,2)
    declared=box(499980,9199995,500050,9200035)
    unknown=box(500040,9200010,500050,9200020)
    obstacle=box(500000,9200020,500006,9200027)
    surface=request['surfaces']
    surface['layers']['routing_surface_candidates']=[dict(type='Feature',geometry=mapping(declared),
        properties=dict(CODE='FROZEN_FREE',basis='SOURCE_REVIEWED_CANDIDATE',review_hash='frozen-input-012'),
        source_document='prepared/design-surfaces.json')]
    surface['layers']['unknown_ground']=[dict(properties={'CODE':'U'},geometry=mapping(unknown))]
    surface['layers']['obstacles_static']=[dict(properties={'CODE':'O'},geometry=mapping(obstacle))]
    if surface_crs=='EPSG:4326':
        to_source=Transformer.from_crs('EPSG:32748','EPSG:4326',always_xy=True).transform
        for rows in surface['layers'].values():
            for row in rows:row['geometry']=mapping(transform(to_source,shape(row['geometry'])))
        surface['crs']=surface_crs
    before=deepcopy(request)
    result=importer.create_project(request,runtime_root=RUNTIME)
    assert result['status']=='READY',result
    data=json.loads(Path(result['input_path']).read_text('utf8'))
    candidates=data['surfaces']['layers']['routing_surface_candidates']
    assert len(candidates)==1
    free=shape(candidates[0]['geometry'])
    assert free.difference(declared.buffer(.000001)).area<.00001
    from shapely.ops import unary_union
    hard=unary_union([shape(row['geometry'])for name in ['buildings','obstacles_static']for row in data['surfaces']['layers'][name]])
    scope=shape(data['surfaces']['layers']['design_scope'][0]['geometry'])
    expected=declared.intersection(scope).difference(hard).difference(unknown)
    assert free.symmetric_difference(expected).area<.00001
    assert free.intersection(hard).area<.00001
    assert candidates[0]['properties']['CODE']=='FROZEN_FREE'
    assert candidates[0]['properties']['basis']=='SOURCE_REVIEWED_CANDIDATE'
    assert candidates[0]['properties']['review_hash']=='frozen-input-012'
    assert candidates[0]['source_document']=='prepared/design-surfaces.json'
    assert request==before


def test_multiple_declared_candidate_faces_keep_gap_closed_and_all_metadata(tmp_path):
    request=payload(tmp_path,2)
    request['surfaces']['layers']['routing_surface_candidates']=[
        dict(geometry=mapping(box(499980,9200000,500010,9200040)),properties={'CODE':'FROZEN_A','basis':'APPROVED_A'}),
        dict(geometry=mapping(box(500020,9200010,500050,9200035)),properties={'CODE':'FROZEN_B','basis':'APPROVED_B'})]
    result=importer.create_project(request,runtime_root=RUNTIME)
    assert result['status']=='READY',result
    data=json.loads(Path(result['input_path']).read_text('utf8'))
    candidates=data['surfaces']['layers']['routing_surface_candidates']
    assert len(candidates)==1
    assert shape(candidates[0]['geometry']).intersection(box(500011,9200000,500019,9200040)).area==0
    metadata=candidates[0]['properties']['source_candidate_metadata']
    assert [row['properties']for row in metadata]==[{'CODE':'FROZEN_A','basis':'APPROVED_A'},
                                                   {'CODE':'FROZEN_B','basis':'APPROVED_B'}]


def test_empty_candidate_declaration_retains_default_scope_ground_semantics(tmp_path):
    request=payload(tmp_path,2)
    request['surfaces']['layers']['routing_surface_candidates']=[]
    result=importer.create_project(request,runtime_root=RUNTIME)
    assert result['status']=='READY',result
    data=json.loads(Path(result['input_path']).read_text('utf8'))
    candidate=data['surfaces']['layers']['routing_surface_candidates'][0]
    assert shape(candidate['geometry']).area==pytest.approx(15572.)
    assert candidate['properties']['basis']=='USER_REVIEWED_INPUT_SCOPE_MINUS_BUILDINGS_AND_UNKNOWNS'


def test_invalid_nonempty_declared_candidate_blocks_and_never_reopens_scope(tmp_path):
    request=payload(tmp_path,2)
    request['surfaces']['layers']['routing_surface_candidates']=[dict(
        geometry=mapping(Point(500000,9200000)),properties={'CODE':'INVALID_POINT'})]
    result=importer.create_project(request,runtime_root=RUNTIME)
    assert result['status']=='BLOCKED'
    assert any('SURFACE_GEOMETRY:routing_surface_candidates'in str(issue)for issue in result['blocking_issues'])
    data=json.loads(Path(result['input_path']).read_text('utf8'))
    assert shape(data['surfaces']['layers']['routing_surface_candidates'][0]['geometry']).is_empty


def test_projected_point_coordinates_are_derived_and_original_evidence_preserved(tmp_path):
    request=payload(tmp_path,1)
    tf=Transformer.from_crs('EPSG:4326',request['metric_crs'],always_xy=True).transform
    for rows in request['layers'].values():
        for row in rows:
            row['geometry']=mapping(transform(tf,shape(row['geometry'])))
            if row['geometry']['type']=='Point':
                row['properties'].update(X=row['geometry']['coordinates'][0],Y=row['geometry']['coordinates'][1])
    request['crs']=request['metric_crs']
    request['layers']['SITE'][0]['properties']['COMMENT']='Confirmed cabinet'
    source_evidence=dict(layer='SITE',code='PM1',field='COMMENT',value='Confirmed cabinet',
                         basis='SURVEY_FACT',source_refs=['CAD_HANDLE:AB8'])
    request['field_evidence']=[source_evidence]
    before=deepcopy(request)
    result=importer.create_project(request,RUNTIME)
    assert result['status']=='READY',result
    original=importer.read(result['input_path'])['original']
    for layer in ('SITE','IMB','BOITE'):
        row=original['layers'][layer][0]
        assert (row['properties']['X'],row['properties']['Y'])==tuple(row['geometry']['coordinates'])
    events={(e['layer'],e['code'],e['field']):e for e in original['field_evidence']}
    assert events['SITE','PM1','COMMENT']==source_evidence
    x=events['SITE','PM1','X']
    assert x['basis']=='DERIVED_WGS84_COORDINATE'
    assert x['source_crs']=='EPSG:32748'
    assert x['source_value']==before['layers']['SITE'][0]['properties']['X']
    assert importer.read(Path(result['input_path']).parent/'source-request.json')==json.loads(json.dumps(before))
    assert request==before


@pytest.mark.parametrize('allocations,expected', [([4,None],[4,1]),([None,None],[3,2]),
    ([4,2],None),([5,None],None),([0,None],None),([-1,None],None),([1.5,None],None)])
def test_partial_allocations_never_replace_explicit_demands(tmp_path,allocations,expected):
    request=payload(tmp_path,1)
    pbo=deepcopy(request['layers']['BOITE'][0]);pbo['properties']['CODE']='P2'
    request['layers']['BOITE'].append(pbo)
    request['service_bindings'].append(dict(imb_code='B1',pbo_code='P2',pm_code='PM1'))
    for binding,allocated in zip(request['service_bindings'],allocations):
        if allocated is not None:binding['allocated_units']=allocated
    result=importer.create_project(request,RUNTIME)
    if expected is None:
        assert result['status']=='BLOCKED',result
        assert 'DEMAND_ALLOCATION' in str(result['blocking_issues'])
    else:
        assert result['status']=='READY',result
        assert [s['units']for s in importer.read(result['input_path'])['buildings']['B1']['slots']]==expected
