"""Real source bundles and vector files exercise the portable review boundary."""
import json
from pathlib import Path

import ezdxf
import geopandas as gpd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from shapely.geometry import Point, LineString

from cad2gis.source_replay import write_bundle, file_hash


@pytest.fixture
def review(tmp_path):
    from services.delivery_review_api import create_delivery_review_router
    project = tmp_path / 'project'
    output = project / 'data/output/web'
    root = output / 'example'
    root.mkdir(parents=True)
    original = tmp_path / 'original.dxf'
    doc = ezdxf.new()
    block = doc.blocks.new('nested')
    child = block.add_line((0, 0), (1, 1))
    insert = doc.modelspace().add_blockref('nested', (5, 5))
    line = doc.modelspace().add_line((2, 2), (8, 8))
    paper = doc.layouts.get('Layout1').add_point((5, 5))
    doc.saveas(original)
    index = write_bundle(original, original, root / 'audit/source_evidence', source_crs=32648)
    (root / 'gpkg').mkdir()
    gpkg = root / 'gpkg/assets.gpkg'
    gpd.GeoDataFrame({'HANDLE': [insert.dxf.handle], 'CODE': ['NODE-A']},
                    geometry=[Point(500010, 1000010)], crs=32648).to_file(gpkg, layer='SITE', driver='GPKG')
    gpd.GeoDataFrame({'HANDLE': ['DERIVED-ROUTE'], 'SOURCE_CABLE_HANDLES': [json.dumps([line.dxf.handle, insert.dxf.handle])]},
                    geometry=[LineString([(500004,1000004),(500016,1000016)])], crs=32648).to_file(gpkg, layer='CABLE', driver='GPKG')
    manifest = {'source': {'name': original.name, 'sha256': index['source_sha256']},
                'crs': {'source_epsg': 32648, 'target_epsg': 32648},
                'layer_counts': {'SITE': 1, 'CABLE': 1}, 'publication_status': 'STAGING', 'artifacts': {}}
    (root / 'conversion_manifest.json').write_text(json.dumps(manifest))
    (root / 'job.json').write_text(json.dumps({'status':'completed','job_id':'example'}))
    binding = dict(schema_version='fiberweave-review-binding-1', source_sha256=index['source_sha256'],
                   source_index_sha256=file_hash(root/'audit/source_evidence/source_index.json'), crs=manifest['crs'],
                   geodata_transform={'applied': True, 'matrix': [2,0,0,2,500000,1000000]})
    (root / 'audit/review-workspace').mkdir()
    (root / 'audit/review-workspace/binding.json').write_text(json.dumps(binding))
    app = FastAPI()
    app.include_router(create_delivery_review_router(output, project))
    client = TestClient(app)
    return dict(client=client, root=root, output=output, project=project, gpkg=gpkg, index=index,
                child=child.dxf.handle, insert=insert.dxf.handle, line=line.dxf.handle,
                paper=paper.dxf.handle, base='/delivery-review/job/example')


def save_points(review, reference_kind='survey'):
    client, base = review['client'], review['base']
    meta = client.get(base).json()
    points = [dict(id=str(i), role='control' if i<4 else 'check', source_x=x, source_y=y,
                   target_x=600000+x, target_y=1100000+y, evidence='Synthetic independent fixture '+str(i),
                   reference_kind=reference_kind, source_sha256=meta['source_sha256'])
              for i,(x,y) in enumerate([(0,0),(10,0),(10,10),(0,10),(3,4),(7,6)])]
    response = client.put(base+'/state', json=dict(expected_revision=0, source_sha256=meta['source_sha256'],
        binding_sha256=meta['binding_sha256'], source_crs='LOCAL',target_crs='EPSG:32648',
        tolerance_m=.01, method='similarity', points=points))
    assert response.status_code == 200, response.text
    state = response.json()
    token = dict(expected_revision=state['revision'],binding_sha256=meta['binding_sha256'])
    response = client.post(base+'/fit',json=token)
    assert response.status_code == 200,response.text
    report = response.json()['report']
    return meta,state,{**token,'report_sha256':report['report_sha256']},report


def test_source_pagination_includes_nested_occurrences_and_bidirectional_lineage(review):
    c,b=review['client'],review['base']
    meta=c.get(b).json()
    assert meta['source_sha256']==review['index']['source_sha256']
    result=c.get(b+'/source',params={'layout':'Model','q':review['child'],'limit':1}).json()
    assert result['returned']==1
    feature=result['features'][0]
    assert feature['geometry']['coordinates'][0]==[5,5]
    assert feature['properties']['root_handle']==review['insert']
    assert len(feature['properties']['business_ids'])==2
    all_source=c.get(b+'/source',params={'limit':1}).json()
    assert all_source['has_more'] and all_source['matched']>1
    business=c.get(b+'/business').json()['features']
    site=next(f for f in business if f['layer']=='SITE')
    assert site['native_geometry']['coordinates']==[5,5]
    cable=next(f for f in business if f['layer']=='CABLE')
    assert set(cable['source_handles'])=={review['line'],review['insert']}


def test_fit_reopen_preview_and_checks_do_not_train(review):
    meta,state,token,report=save_points(review)
    c,b=review['client'],review['base']
    assert report['status']=='VALIDATED_AT_CHECK_POINTS'
    assert c.get(b+'/state').json()['points']==state['points']
    preview=c.post(b+'/preview',json=token)
    assert preview.status_code==200,preview.text
    site=next(f for f in preview.json()['features'] if f['layer']=='SITE')
    assert site['delivery_geometry']['coordinates']==pytest.approx([600005,1100005])
    assert preview.json()['engineering_approval'] is False
    payload={**state,'expected_revision':state['revision']}
    payload['points'][-1]['target_x']+=5
    updated=c.put(b+'/state',json=payload)
    assert updated.status_code==200,updated.text
    failed=c.post(b+'/fit',json={**token,'expected_revision':updated.json()['revision']}).json()['report']
    assert failed['parameters']==report['parameters']
    assert failed['status']=='FAILED_TOLERANCE'
    assert c.post(b+'/preview',json=token).status_code==409


def test_wrong_source_and_stale_revision_rejected_without_overwrite(review):
    meta,state,token,report=save_points(review)
    c,b=review['client'],review['base']
    payload={**state,'expected_revision':0}
    assert c.put(b+'/state',json=payload).status_code==409
    payload['expected_revision']=state['revision']
    payload['points'][0]['source_sha256']='f'*64
    assert c.put(b+'/state',json=payload).status_code==400
    assert c.get(b+'/state').json()['revision']==state['revision']


def test_modified_bound_source_rejected(review):
    save_points(review)
    path=review['root']/'audit/source_evidence/source.dxf'
    path.write_bytes(path.read_bytes()+b'\n')
    assert review['client'].get(review['base']).status_code==409


def test_changed_delivery_rejects_old_preview(review):
    _,_,token,_=save_points(review)
    review['gpkg'].write_bytes(review['gpkg'].read_bytes()+b'changed')
    response=review['client'].post(review['base']+'/preview',json=token)
    assert response.status_code==409


def test_basemap_reference_cannot_become_survey_accuracy(review):
    _,_,token,_=save_points(review,'basemap')
    response=review['client'].post(review['base']+'/preview',json=token)
    assert response.status_code==200,response.text
    assert response.json()['accuracy_class']=='RELATIVE_REFERENCE_ONLY'
    assert response.json()['engineering_approval'] is False


def test_apply_creates_reopenable_version_without_modifying_parent(review):
    _,_,token,_=save_points(review)
    c,b=review['client'],review['base']
    parent_bytes=review['gpkg'].read_bytes()
    original_bytes=(review['root']/'audit/source_evidence/original.dxf').read_bytes()
    preview=c.post(b+'/preview',json=token).json()
    response=c.post(b+'/apply',json={**token,'preview_sha256':preview['preview_sha256']})
    assert response.status_code==200,response.text
    version=response.json()['version']
    assert version['status']=='DERIVED_DELIVERY_REVIEW_REQUIRED'
    assert review['gpkg'].read_bytes()==parent_bytes
    assert (review['root']/'audit/source_evidence/original.dxf').read_bytes()==original_bytes
    vm=c.get(version['api_base']).json()
    assert vm['registration_applied'] and vm['parent']['api_base']==b
    features=c.get(version['api_base']+'/business').json()['features']
    assert next(f for f in features if f['layer']=='SITE')['delivery_geometry']['coordinates']==pytest.approx([600005,1100005])
    assert c.post(version['api_base']+'/apply',json={**token,'preview_sha256':preview['preview_sha256']}).status_code==409
    assert c.get(version['api_base']+'/bundle').status_code==200
    assert len(c.get(b).json()['versions'])==1
    assert c.get(version['api_base']+'/state').json()['points']
    assert version['qgis_status']['status']=='COMPLETED'
    assert vm['artifacts']['qgis_project']
    again=c.post(b+'/apply',json={**token,'preview_sha256':preview['preview_sha256']})
    assert again.status_code==200 and again.json()['reused']
    assert again.json()['version']['id']==version['id']
    qgz=review['output']/'_delivery_reviews/versions'/version['id']/'delivery/FiberWeave.qgz'
    qgz.write_bytes(qgz.read_bytes()+b'modified')
    assert c.get(version['api_base']).status_code==409
    assert c.post(b+'/apply',json={**token,'preview_sha256':preview['preview_sha256']}).status_code==409


def test_handover_adoption_download_restore_and_stale_selection(review):
    import io
    import zipfile
    c,b=review['client'],review['base']
    first=c.get(b+'/handover').json()
    assert first['next_action']['id']=='inspect'
    _,_,token,_=save_points(review)
    assert c.get(b+'/handover').json()['next_action']['id']=='preview'
    preview=c.post(b+'/preview',json=token).json()
    assert c.get(b+'/handover').json()['next_action']['id']=='apply'
    version=c.post(b+'/apply',json={**token,'preview_sha256':preview['preview_sha256']}).json()['version']
    flow=c.get(b+'/handover').json()
    assert flow['next_action']['id']=='versions'
    assert flow['versions'][0]['comparison']['feature_count']==2
    payload=dict(version_id=version['id'],expected_selection_revision=0,binding_sha256=flow['binding_sha256'])
    parent_hash=file_hash(review['gpkg'])
    assert c.post(b+'/adopt',json=payload).status_code==200
    assert c.post(b+'/adopt',json=payload).status_code==409
    flow=c.get(b+'/handover').json()
    assert flow['next_action']['id']=='download'
    assert flow['selected']['id']==version['id']
    bundle=c.get(b+'/selected/bundle')
    assert bundle.status_code==200
    with zipfile.ZipFile(io.BytesIO(bundle.content)) as archive:
        assert json.loads(archive.read('conversion_manifest.json'))['conversion_run_id']==version['id']
    assert c.post(b+'/adopt',json={**payload,'version_id':'unrelated','expected_selection_revision':1}).status_code==409
    assert c.post(b+'/adopt',json={**payload,'version_id':None,'expected_selection_revision':1}).status_code==200
    assert c.get(b+'/handover').json()['selected']['kind']=='job'
    assert file_hash(review['gpkg'])==parent_hash


def test_unvalidated_version_cannot_be_adopted(review,monkeypatch):
    from cad2gis.delivery_review import DeliveryReview
    monkeypatch.setattr(DeliveryReview,'_package_qgis',lambda *args:dict(status='FAILED',passed=False))
    c,b=review['client'],review['base']
    _,_,token,_=save_points(review)
    preview=c.post(b+'/preview',json=token).json()
    v=c.post(b+'/apply',json={**token,'preview_sha256':preview['preview_sha256']}).json()['version']
    flow=c.get(b+'/handover').json()
    assert c.post(b+'/adopt',json=dict(version_id=v['id'],expected_selection_revision=0,
        binding_sha256=flow['binding_sha256'])).status_code==409
    assert c.get(b+'/handover').json()['selected']['kind']=='job'


def test_local_package_session_has_same_api_without_registering_arbitrary_paths(review):
    from services.review_session import create_app
    app=create_app(review['root'],review['output']/'local-review')
    with TestClient(app) as client:
        base='/delivery-review/package/current'
        assert client.get(base+'/handover').json()['source_sha256']==review['index']['source_sha256']
        assert client.get(base+'/business').status_code==200
        assert client.get('/delivery-review/package/unregistered').status_code==404
        assert client.get(base+'/selected/bundle').status_code==200


def test_reconversion_starts_fresh_review_and_preserves_old_source_bound_state(review):
    from cad2gis.delivery_review import DeliveryReview
    meta,state,token,_=save_points(review)
    service=DeliveryReview(review['output'],review['project'])
    previous=service._session(service.load('job','example'))/'state.json'
    before=previous.read_bytes()
    path=review['root']/'conversion_manifest.json'
    manifest=json.loads(path.read_text())
    manifest['conversion_run_id']='new-conversion'
    path.write_text(json.dumps(manifest))
    c,b=review['client'],review['base']
    fresh=c.get(b+'/state')
    assert fresh.status_code==200 and fresh.json()['points']==[]
    assert c.get(b+'/handover').json()['selection']['revision']==0
    assert c.post(b+'/preview',json=token).status_code==409
    assert previous.read_bytes()==before


def test_path_traversal_and_invalid_point_coordinates_are_rejected(review):
    c,b=review['client'],review['base']
    assert c.get('/delivery-review/job/C:evil').status_code==400
    assert c.get(b+'/files/..%2F..%2Foutside').status_code==400
    assert c.post(b+'/point',json={'longitude':181,'latitude':0,'target_crs':'EPSG:32648'}).status_code==400
    point=c.post(b+'/point',json={'longitude':105,'latitude':10,'target_crs':'EPSG:32648'})
    assert point.status_code==200 and point.json()['target_x']==pytest.approx(500000)


def test_incomplete_draft_can_reopen_but_cannot_fit(review):
    c,b=review['client'],review['base'];meta=c.get(b).json()
    payload=dict(expected_revision=0,binding_sha256=meta['binding_sha256'],source_sha256=meta['source_sha256'],
        points=[dict(id='draft',role='control',evidence='',reference_kind='other',source_sha256=meta['source_sha256'],
                     source_x=2,source_y=2,target_x=None,target_y=None)],method='similarity',target_crs='',tolerance_m=None)
    response=c.put(b+'/state',json=payload)
    assert response.status_code==200,response.text
    assert c.get(b+'/state').json()['points'][0]['target_x'] is None
    assert c.post(b+'/fit',json={**payload,'expected_revision':1}).status_code==400


def test_exact_occurrence_and_viewport_filters_are_not_fuzzy_search(review):
    c,b=review['client'],review['base']
    occurrence=next(r['occurrence_id'] for r in review['index']['records'] if r['handle']==review['child'])
    result=c.get(b+'/source',params={'occurrence_ids':occurrence}).json()
    assert [f['id'] for f in result['features']]==[occurrence]
    result=c.get(b+'/source',params={'handles':review['insert']}).json()
    assert all(f['properties']['root_handle']==review['insert'] for f in result['features'])
    assert c.get(b+'/source',params={'bbox':'100,100,101,101'}).json()['matched']==0
    assert c.get(b+'/source',params={'bbox':'5,5,1,1'}).status_code==400


def test_corpus_catalog_binding_is_shared_but_parent_is_read_only(review):
    import shutil
    corpus=review['project']/'data/cad_input'
    delivery=corpus/'deliveries/drawing'
    shutil.copytree(review['root'],delivery)
    (corpus/'current.json').write_text(json.dumps(dict(phase='fixture-v1',drawings=[dict(id='drawing',delivery='deliveries/drawing',source_sha256=review['index']['source_sha256'])])))
    c=review['client'];base='/delivery-review/corpus/drawing'
    meta=c.get(base).json()
    assert meta['phase']=='fixture-v1'
    assert c.get('/delivery-review/catalog').json()['items'][0]['api_base']==base
    before={p.relative_to(delivery).as_posix():file_hash(p) for p in delivery.rglob('*') if p.is_file()}
    local={**review,'base':base};save_points(local)
    assert before=={p.relative_to(delivery).as_posix():file_hash(p) for p in delivery.rglob('*') if p.is_file()}


def test_report_tampering_and_outside_control_hull_are_rejected(review):
    from cad2gis.delivery_review import DeliveryReview
    _,_,token,_=save_points(review)
    service=DeliveryReview(review['output'],review['project'])
    context=service.load('job','example');session=service._session(context)
    state=json.loads((session/'state.json').read_text())
    state['report']['parameters']['matrix'][0][0]+=1
    (session/'state.json').write_text(json.dumps(state))
    assert review['client'].post(review['base']+'/preview',json=token).status_code==400


def test_extrapolation_and_unknown_parent_transform_fail_closed(review):
    c,b=review['client'],review['base']
    _,state,token,_=save_points(review)
    # All checks remain within this smaller hull, but the delivery cable does not.
    for point in state['points']:
        point['source_x']/=2;point['source_y']/=2
        point['target_x']=600000+point['source_x'];point['target_y']=1100000+point['source_y']
    response=c.put(b+'/state',json={**state,'expected_revision':state['revision']})
    token['expected_revision']=response.json()['revision']
    fitted=c.post(b+'/fit',json=token).json()['report'];token['report_sha256']=fitted['report_sha256']
    assert c.post(b+'/preview',json=token).status_code==400
    binding_path=review['root']/'audit/review-workspace/binding.json'
    binding=json.loads(binding_path.read_text());binding.pop('geodata_transform');binding_path.write_text(json.dumps(binding))
    # New source binding cannot reuse an earlier fit or preview.
    assert c.post(b+'/preview',json=token).status_code==409


def test_state_directory_link_cannot_redirect_writes(review,tmp_path):
    from cad2gis.delivery_review import DeliveryReview
    service=DeliveryReview(review['output'],review['project']);context=service.load('job','example')
    session=service._session(context);session.mkdir(parents=True)
    outside=tmp_path/'outside';outside.mkdir()
    try:
        (session/'reports').symlink_to(outside,target_is_directory=True)
    except OSError:
        pytest.skip('Windows developer-mode symlink permission unavailable')
    meta=review['client'].get(review['base']).json()
    with pytest.raises(AssertionError):save_points(review)
    assert not list(outside.iterdir())


def test_job_identifiers_accept_actual_chinese_upload_names(review):
    import shutil
    shutil.copytree(review['root'],review['output']/'图纸_12345678')
    response=review['client'].get('/delivery-review/job/图纸_12345678')
    assert response.status_code==200,response.text


def test_module_and_leaflet_assets_have_executable_mime(review):
    c=review['client']
    for name in ('workspace.mjs','workspace-model.mjs','leaflet.js'):
        response=c.get('/delivery-review/assets/'+name)
        assert response.status_code==200,response.text
        assert response.headers['content-type'].startswith('application/javascript')
    assert c.get('/delivery-review/assets/leaflet.css').headers['content-type'].startswith('text/css')


def test_paper_space_source_pick_cannot_be_saved_or_fitted(review):
    from cad2gis.delivery_review import DeliveryReview
    _,state,token,_=save_points(review)
    occurrence=next(r['occurrence_id'] for r in review['index']['records'] if r['handle']==review['paper'])
    state['points'][0]['source_occurrence_id']=occurrence
    response=review['client'].put(review['base']+'/state',json={**state,'expected_revision':state['revision']})
    assert response.status_code==400,response.text
    assert 'Model' in response.json()['detail']
    # An older server may already have saved a paper pick. Reopening that
    # session must not bypass the same check when a new fit is requested.
    service=DeliveryReview(review['output'],review['project'])
    path=service._session(service.load('job','example'))/'state.json'
    existing=json.loads(path.read_text());existing['points'][0]['source_occurrence_id']=occurrence
    path.write_text(json.dumps(existing))
    assert review['client'].post(review['base']+'/fit',json=token).status_code==400


def test_point_target_crs_cannot_be_reinterpreted_in_another_zone(review):
    _,state,token,_=save_points(review)
    state['points'][0]['target_crs']='EPSG:32649'
    response=review['client'].put(review['base']+'/state',json={**state,'expected_revision':state['revision']})
    assert response.status_code==400,response.text
    assert 'CRS' in response.json()['detail']
    assert review['client'].get(review['base']+'/state').json()['revision']==state['revision']
    # Equivalent spellings are allowed: this is a CRS identity check, not a
    # string comparison that rejects valid imported control tables.
    state['points'][0]['target_crs']='urn:ogc:def:crs:EPSG::32648'
    response=review['client'].put(review['base']+'/state',json={**state,'expected_revision':state['revision']})
    assert response.status_code==200,response.text
