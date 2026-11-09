"""Immutable existing-network baseline, distinct from a cold survey design."""
from copy import deepcopy
from pathlib import Path
from uuid import uuid5,NAMESPACE_URL
import json
from .eight_layer_output import LAYERS,load_schema,normalise_properties
from .mode_inputs import prepare_design_input
from cad2gis.scene.models import EngineeringPackage,EngineeringObject,SceneManifest,VersionSet,SourceIdentity,SourceRecord,stable_uuid,fingerprint


def assert_existing_assets_preserved(baseline,candidate_assets):
    candidates={r['id']:r for r in candidate_assets}
    if len(candidates)!=len(candidate_assets):raise ValueError('COMPLETION_CANDIDATE_DUPLICATE_ID')
    for old in baseline['design_input']['network_assets']:
        new=candidates.get(old['id'])
        if new is None:raise ValueError('COMPLETION_EXISTING_ASSET_REMOVED')
        if new['object_type']!=old['object_type']:raise ValueError('COMPLETION_EXISTING_ASSET_CLASS_CHANGED')
        if old['action'] in {'KEEP','LOCK'} and fingerprint(new)!=fingerprint(old):raise ValueError('COMPLETION_LOCKED_OR_KEPT_ASSET_CHANGED')
    return dict(status='PASS',preserved_existing_assets=len(baseline['design_input']['network_assets']))


def prepare_existing_network(layers,*,dataset_id,crs,source_pins,source_metadata=None):
    if set(layers)!=set(LAYERS):raise ValueError('COMPLETION_EIGHT_SOURCE_LAYERS_REQUIRED')
    if not dataset_id or not source_pins:raise ValueError('COMPLETION_SOURCE_IDENTITY_REQUIRED')
    before=fingerprint(layers);schema=load_schema();source_hash=fingerprint(source_pins);sid=SourceIdentity(provider='USER_EXISTING_GIS',dataset_id=dataset_id,native_id='SOURCE_DATASET');source_uuid=stable_uuid(sid)
    manifest=SceneManifest(scene_uuid=uuid5(NAMESPACE_URL,dataset_id+':completion-baseline'),project_uuid=uuid5(NAMESPACE_URL,dataset_id),versions=VersionSet(ruleset='EXISTING-NETWORK-INTAKE-1',producer='CAD2GIS',source_profile='EXISTING_GIS_CANONICAL_FIELDS'),sample_kind='REAL',project_crs=crs,crs_confirmed=True,sources=[SourceRecord(source_uuid=source_uuid,identity=sid,sha256=source_hash,license='LOCAL_USER_SUPPLIED_RESEARCH_DATA',captured_at='SOURCE_VERSION_AS_PINNED',source_crs=crs,project_crs=crs,confirmed=False)],missing_items=['SOURCE_DRAWING_IS_NOT_NEW_FIELD_VERIFICATION','COMPLETION_OPTIMIZATION_REQUIRES_SEPARATE_ADAPTER_AND_INCREMENTAL_DEMAND'])
    package=EngineeringPackage(manifest=manifest);identity_map=[];seen=set();native_counts={}
    for layer,rows in layers.items():
        for r in rows:
            props=normalise_properties(r['properties'],layer=layer);handle=props.get('HANDLE');code=props.get('CODE');native=str(handle or code or r.get('native_id') or '')
            if not native:raise ValueError('COMPLETION_NATIVE_IDENTITY_MISSING')
            native_counts[layer,native]=native_counts.get((layer,native),0)+1
    for layer,rows in layers.items():
        for r in rows:
            props=normalise_properties(r['properties'],layer=layer);code=props.get('CODE');native=str(props.get('HANDLE') or code or r.get('native_id'))
            if native_counts[layer,native]>1:
                instance=props.get('INSTANCE_ID') or r.get('native_id')
                if instance is None:raise ValueError('COMPLETION_NATIVE_IDENTITY_AMBIGUOUS')
                native+=':'+str(instance)
            identity=SourceIdentity(provider='USER_EXISTING_GIS',dataset_id=dataset_id,native_id=layer+':'+native);key=stable_uuid(identity)
            if key in seen:raise ValueError('COMPLETION_DUPLICATE_NATIVE_IDENTITY')
            geometry=json.loads(json.dumps(r['geometry'],allow_nan=False))
            seen.add(key);obj=EngineeringObject(fw_uuid=key,object_type=layer,state='FACT',code=code,source_identity=identity,geometry=geometry,properties=deepcopy(props),source_original_properties=deepcopy(r['properties']));package.objects.append(obj);identity_map.append(dict(id=str(key),layer=layer,code=code,source_native_id=identity.native_id))
    actions={str(o.fw_uuid):'LOCK' for o in package.objects if o.object_type in {'SITE','BOITE','PTECH','CABLE','INFRASTRUCTURE'}}
    # Import existing SITE records as fixed source observations, never generate
    # new SITE points or turn their drawing deployment state into a new permit.
    package.design_input_authority={str(o.fw_uuid):dict(role='KNOWN_SITE',basis='SOURCE_OBSERVATION',source_digest=source_hash) for o in package.objects if o.object_type=='SITE'}
    admitted=prepare_design_input(package,mode='NETWORK_COMPLETION',asset_actions=actions).to_record();objects={str(o.fw_uuid):o.to_record() for o in package.objects};schema_sets={k:set(v) for k,v in schema.items()}
    for asset in admitted['network_assets']:
        old=objects[asset['id']];expected={k:v for k,v in old['properties'].items() if k in schema_sets[asset['object_type']]};expected['CODE']=old['code']
        if asset['action']!='LOCK' or asset['geometry']!=old['geometry'] or asset['properties']!=expected:raise ValueError('COMPLETION_EXISTING_ASSET_CHANGED')
    for premise in admitted['premises']:
        expected={k:v for k,v in objects[premise['id']]['properties'].items() if k in schema_sets['IMB']}
        if premise['properties']!=expected:raise ValueError('COMPLETION_EXISTING_PREMISE_CONNECTION_CHANGED')
    if fingerprint(layers)!=before:raise ValueError('COMPLETION_INPUT_MUTATED')
    codes={k:{r['properties'].get('CODE') for r in v if r['properties'].get('CODE')} for k,v in layers.items()};issues=[];canonical={k:[normalise_properties(r['properties']) for r in rows] for k,rows in layers.items()};cables={p['CODE']:p for p in canonical['CABLE'] if p.get('CODE')}
    for layer,fields,targets in [('CABLE',['ORIGINE','EXTREMITE'],codes['SITE']|codes['BOITE']),('BOITE',['CABLE_AMONT'],codes['CABLE']),('IMB',['BPE_CODE'],codes['BOITE'])]:
        for r in layers[layer]:
            p=normalise_properties(r['properties'])
            for field in fields:
                v=p.get(field)
                eligible=targets|codes['IMB'] if layer=='CABLE' and field=='EXTREMITE' and p.get('TYPE_CABLE')=='RACCORDEMENT' else targets
                if v in (None,'','NA','NR') or v not in eligible:issues.append(dict(layer=layer,code=p.get('CODE'),field=field,value=v,reason='SOURCE_REFERENCE_MISSING_OR_OUTSIDE_BASELINE'))
    representation_notes=[dict(layer='BOITE',code=p.get('CODE'),field='CABLE_AMONT',value=p['CABLE_AMONT'],reason='KNOWN_SOURCE_CABLE_NOT_DIRECT_ENDPOINT_REQUIRES_SOURCE_TOPOLOGY_ADAPTER_NOT_AUTOMATIC_ERROR') for p in canonical['BOITE'] if p.get('CABLE_AMONT') in cables and cables[p['CABLE_AMONT']].get('EXTREMITE')!=p.get('CODE')]
    proposals=[]
    for issue in issues:
        if issue['layer']=='BOITE' and issue['field']=='CABLE_AMONT':
            incoming=[p['CODE'] for p in canonical['CABLE'] if p.get('EXTREMITE')==issue['code'] and p.get('CODE')]
            if len(incoming)==1:proposals.append(dict(layer='BOITE',code=issue['code'],field='CABLE_AMONT',old_value=issue['value'],proposed_value=incoming[0],rule='UNIQUE_SOURCE_INCOMING_CABLE',source_refs=[f'CABLE:{incoming[0]}'],fits_official_field_width=len(incoming[0].encode('utf8'))<=schema['BOITE']['CABLE_AMONT']['width'],applied=False,required_action='REVIEW_AND_EXPLICIT_MODIFY_NOT_LOCK_OVERRIDE'))
    return dict(version='EXISTING-NETWORK-BASELINE-1',mode='NETWORK_COMPLETION',dataset_id=dataset_id,source_pins=deepcopy(source_pins),source_metadata=deepcopy(source_metadata or {}),source_layer_counts={k:len(v) for k,v in layers.items()},baseline_package=package.to_record(),design_input=admitted,identity_map=identity_map,source_content_digest=before,admitted_digest=admitted['input_digest'],verification=dict(status='PASS',all_existing_assets_locked=True,asset_count=len(actions),source_codes_geometries_topology_and_fibre_usage_preserved=True,premise_connections_preserved=True,all_eight_layers_retained_in_baseline=True,source_unchanged=True),source_reference_issues=issues,reference_repair_proposals=proposals,source_upstream_representation_notes=representation_notes,optimization_performed=False,optimization_adapter_ready=False,not_rebuilt_as_from_survey=True,needed_next=['Explicit completion target/new demand or source defect scope','Incremental routing/capacity/cost adapter honoring KEEP/MODIFY/LOCK','Source deployment state and carrier availability pricing retained; existing drawing geometry does not mean free installed infrastructure'])
