"""Evidence-bearing official fields for new designs, preserving source assets.

Business rows stay inside the 141-column FiberHome contract. Source SITE/IMB
facts and algorithmic topology are distinct; image guesses never fill hardware.
"""
from collections import Counter,defaultdict
from copy import deepcopy
import math
from pathlib import Path
import networkx as nx
from functools import lru_cache
from cad2gis.scene.models import fingerprint
from .eight_layer_output import load_schema,validate_package

COUNTS=dict(SITE=16,BOITE=25,PTECH=18,IMB=32,CABLE=24,INFRASTRUCTURE=13,ZPM=7,ZNRO=6)
UNKNOWN={'','NA','N/A','NR','NULL','NONE'}
PROTECTED={'CODE','ORIGINE','EXTREMITE','CODE_INFRA','CABLE_AMONT','BPE_CODE','CAPACITE','NB_LOC_TOT','NB_LOGEMENT','LONGUEUR','X','Y'}


def _missing(v):return v is None or (isinstance(v,str) and v.strip().upper() in UNKNOWN)


@lru_cache(maxsize=8)
def _domains(profile):
    from cad2gis.qgis_value_domains import load_profile_value_maps
    return {key:frozenset(o.value for o in options) for key,options in load_profile_value_maps(Path(__file__).resolve().parents[2],profile).value_maps.items()}


def _flag(layer,field,value,domains):
    allowed=domains.get((layer,field),set())
    if {'OUI','NON'}<=set(allowed):return {'0':'NON','0.0':'NON','FALSE':'NON','1':'OUI','1.0':'OUI','TRUE':'OUI'}.get(str(value).strip().upper(),value)
    return value


def _typed(value,field):
    if _missing(value):return None
    kind=field['type']
    if kind=='Text':value=str(int(value)) if isinstance(value,(int,float)) and not isinstance(value,bool) and float(value).is_integer() else str(value)
    elif kind=='Integer':
        if isinstance(value,bool) or not float(value).is_integer():raise ValueError('DESIGN_SOURCE_INTEGER')
        value=int(value)
    else:
        value=float(value)
        if not math.isfinite(value):raise ValueError('DESIGN_SOURCE_FINITE')
    if kind=='Text' and len(value.encode('utf8'))>field['width']:raise ValueError('DESIGN_SOURCE_FIELD_WIDTH')
    return value


def _protected(package):
    return fingerprint(dict(rows={layer:[dict(geometry=r['geometry'],properties={k:v for k,v in r['properties'].items() if k in PROTECTED}) for r in rows] for layer,rows in package['layers'].items()},relationships=package['relationships'],associations=package['association_expectations']))


def _expected_topology_fields(package):
    index={layer:{r['properties']['CODE']:r for r in rows} for layer,rows in package['layers'].items()}
    expected={};unresolved=[]
    devices={**index['SITE'],**index['BOITE']};g=nx.DiGraph();g.add_nodes_from(devices)
    for row in index['CABLE'].values():p=row['properties'];g.add_edge(p['ORIGINE'],p['EXTREMITE'])
    if not nx.is_directed_acyclic_graph(g) or any(g.in_degree(n)>1 for n in g):raise ValueError('DESIGN_HIERARCHY_NOT_A_TREE')
    pms={c for c,r in index['SITE'].items() if r['properties']['TYPE']=='PM'};desc={n:({n} if n in pms else set()) for n in g}
    for n in reversed(list(nx.topological_sort(g))):
        for child in g.successors(n):desc[n]|=desc[child]
    def upstream_pm(n):
        while n not in pms:
            parents=list(g.predecessors(n))
            if not parents:return None
            n=parents[0]
        return n
    cable_roles={}
    for code,row in index['CABLE'].items():
        p=row['properties'];down=desc[p['EXTREMITE']];up=upstream_pm(p['ORIGINE'])
        if down:role='TRANSPORT';owners=down
        elif up:role='RACCORDEMENT' if p['EXTREMITE'] in index.get('IMB',{}) else 'VERTICALITE' if p['MODE_POSE']=='COLONNE MONTANTE' else 'DISTRIBUTION';owners={up}
        else:role=None;owners=set()
        if role:expected['CABLE',code,'TYPE_CABLE']=role;cable_roles[code]=role
        expected['CABLE',code,'REF_PM']=next(iter(owners)) if len(owners)==1 else None
        if len(owners)!=1 and down:unresolved.append(dict(layer='CABLE',code=code,field='REF_PM',reason='SHARED_TRANSPORT_HAS_MULTIPLE_PM_ROOTS'))
    for code,row in index['BOITE'].items():
        down=desc[code];up=upstream_pm(code);role='TRANSPORT' if down else 'DISTRIBUTION' if up else None;owners=down if down else {up} if up else set()
        expected['BOITE',code,'TYPE_STRUCTURE']=role
        expected['BOITE',code,'REF_PM']=next(iter(owners)) if len(owners)==1 else None
    carried=defaultdict(set)
    for rel in package['relationships']['cable_infrastructure']:
        if rel['cable_code'] in cable_roles:
            role=cable_roles[rel['cable_code']]
            # VERTICALITE is an optical CABLE role; the official carrier
            # logical domain groups the riser into the distribution network.
            carried[rel['infrastructure_code']].add('DISTRIBUTION' if role in {'VERTICALITE','RACCORDEMENT'} else role)
    for code,roles in carried.items():
        expected['INFRASTRUCTURE',code,'TYPE_LOG']=next(iter(roles)) if len(roles)==1 else None
        if len(roles)!=1 and roles:unresolved.append(dict(layer='INFRASTRUCTURE',code=code,field='TYPE_LOG',reason='CONFLICTING_CARRIED_CABLE_ROLES',candidate_roles=sorted(roles)))
    return expected,unresolved


def enrich_design_fields(package,profile,*,mode='FROM_SURVEY'):
    if mode!='FROM_SURVEY':raise ValueError('COMPLETION_FIELDS_REQUIRE_PRESERVED_ASSET_ADAPTER')
    if 'field_convergence' in package:validate_field_convergence(package)
    validate_package(package);out=deepcopy(package);schema=load_schema();before=_protected(out);profile_digest=fingerprint(profile)
    index={layer:{r['properties']['CODE']:r for r in rows} for layer,rows in out['layers'].items()};evidence={(e['layer'],e['code'],e['field']):deepcopy(e) for e in out['field_evidence']};unresolved=[];domain_profile=profile.get('value_domain_profile','morocco');domains=_domains(domain_profile)
    for layer,items in index.items():
        for code,row in items.items():
            for field,old in row['properties'].items():
                value=_flag(layer,field,old,domains)
                if value!=old:
                    row['properties'][field]=value;evidence[layer,code,field]=dict(layer=layer,code=code,field=field,value=value,raw_value=old,basis='RULE_INFERRED',rule_id='DOMAIN_BINARY_FLAG_TO_FRENCH_YN',source_refs=[f'OFFICIAL_VALUE_DOMAIN:{layer}.{field}'],confidence=1.,scope='OBJECT',review_status='SOURCE_ENCODING_NORMALIZATION')
    def put(layer,code,field,value,rule,basis='GENERATED_DESIGN',refs=(),source=False):
        if field not in schema[layer]:return
        raw=value;value=_flag(layer,field,value,domains);normalized=value!=raw
        if normalized:rule='DOMAIN_BINARY_FLAG_TO_FRENCH_YN';basis='RULE_INFERRED'
        value=_typed(value,schema[layer][field])
        if value is None:return
        row=index[layer][code]['properties'];current=row[field]
        if source and field in PROTECTED:
            if not _missing(current) and current!=value:raise ValueError('DESIGN_SOURCE_PROTECTED_CONFLICT:'+layer+'.'+field)
            return
        if not _missing(current) and current!=value:
            raise ValueError('DESIGN_EXISTING_FIELD_CONFLICT:'+layer+'.'+field)
        else:row[field]=value
        evidence[layer,code,field]=dict(layer=layer,code=code,field=field,value=value,basis=basis,rule_id=rule,source_refs=list(refs),confidence=1.0 if basis in {'SURVEY_FACT','TOPOLOGY_STRICT'} else .7,scope='OBJECT' if source else 'GENERATED_DESIGN',review_status='SOURCE_DRAWING_ATTRIBUTE' if source else 'UNCONFIRMED_DESIGN')
        if normalized:evidence[layer,code,field]['raw_value']=raw
    # Retain drawing facts for fixed SITE and premise metadata. Existing manual
    # PBO assignment is excluded: that relation belongs to this solved design.
    for layer in ['SITE','IMB']:
        for code,props in profile.get('source_properties',{}).get(layer,{}).items():
            if code not in index[layer]:continue
            if props.get('CODE') not in (None,code):raise ValueError('DESIGN_SOURCE_CODE_BINDING')
            for field,value in props.items():
                if field=='BPE_CODE' or field in {'X','Y','COMMENT'}:continue
                put(layer,code,field,value,'SOURCE_DRAWING_ATTRIBUTE','SURVEY_FACT',[f'SOURCE_OBJECT:{layer}:{code}',f'PROFILE:{profile_digest}'],source=True)
    project=profile.get('project_values',{})
    for layer,items in index.items():
        for code,row in items.items():
            for field in ['REF_PLAQUE','REF_NRO','PROPRIETAIRE','GESTIONNAIRE','CODE_POSTAL']:
                if field in row['properties'] and _missing(row['properties'][field]) and field in project:put(layer,code,field,project[field],'UNIQUE_SOURCE_PROJECT_ATTRIBUTE','RULE_INFERRED',[f'PROJECT_FIELD:{field}',f'PROFILE:{profile_digest}'])
            if layer=='BOITE' and _missing(row['properties'].get('VILLE')):put(layer,code,'VILLE',project.get('VILLE'),'UNIQUE_SOURCE_PROJECT_ATTRIBUTE','RULE_INFERRED',[f'PROJECT_FIELD:VILLE',f'PROFILE:{profile_digest}'])
    expected,unresolved=_expected_topology_fields(out)
    for (layer,code,field),value in expected.items():
        if value is not None:
            rule='UNIQUE_PM_GRAPH_OWNER' if field=='REF_PM' else 'UNIQUE_CARRIED_CABLE_ROLE' if field=='TYPE_LOG' else 'OPTICAL_SITE_HIERARCHY'
            put(layer,code,field,value,rule,'TOPOLOGY_STRICT',[f'TOPOLOGY:{layer}:{code}'])
        elif index[layer][code]['properties'][field] is not None:raise ValueError('DESIGN_TOPOLOGY_FIELD_CONFLICT:'+layer+'.'+field)
    # Reuse conversion-stage planned/undeployed semantics. Planned core demand
    # remains in model relations, never disguised as already deployed fibres.
    for layer in ['BOITE','CABLE','INFRASTRUCTURE']:
        for code,row in index[layer].items():
            put(layer,code,'STATUT',profile.get('planned_status','EN PROJET'),'NEW_ASSET_PLANNED_STATE','PROFILE_DEFAULT',['DESIGN_MODE:FROM_SURVEY'])
            if layer=='CABLE':
                put(layer,code,'TYPE_PROP','CONSTRUCTION','PLANNED_CONSTRUCTION_PROPERTY','PROFILE_DEFAULT',['STATUT:EN PROJET'])
                put(layer,code,'NB_FIBRE_UTIL',0,'PLANNED_UNALLOCATED_FIBRES','PROFILE_DEFAULT',['STATUT:EN PROJET'])
                put(layer,code,'NB_FIBRE_DISP',row['properties']['CAPACITE'],'PLANNED_UNALLOCATED_FIBRES','PROFILE_DEFAULT',['STATUT:EN PROJET','CAPACITE'])
    model_refs={(r['layer'],r['code']):r['model_id'] for r in out['relationships']['model_codes']};ledger=[]
    for layer,items in index.items():
        for code,row in items.items():
            for field,value in row['properties'].items():
                e=deepcopy(evidence.get((layer,code,field),{}))
                if value is None:e=dict(layer=layer,code=code,field=field,value=None,basis='MISSING',rule_id='EXTERNAL_OR_UNCONFIRMED_ATTRIBUTE',source_refs=[],confidence=0.,scope='OBJECT',review_status='PENDING')
                else:
                    e.update(layer=layer,code=code,field=field,value=value)
                    e.setdefault('rule_id','VERIFIED_DESIGN_ADAPTER_VALUE');e.setdefault('source_refs',[f'MODEL:{model_refs.get((layer,code),code)}']);e.setdefault('confidence',.7);e.setdefault('scope','GENERATED_DESIGN');e.setdefault('review_status','UNCONFIRMED_DESIGN')
                ledger.append(e)
    out['field_evidence']=ledger
    if _protected(out)!=before:raise ValueError('DESIGN_FIELD_PASS_CHANGED_GEOMETRY_TOPOLOGY_OR_QUANTITIES')
    out['field_convergence']=dict(version='1',source_profile_digest=profile_digest,source_pins=deepcopy(profile.get('source_pins',{})),field_counts=COUNTS,value_domain_profile=domain_profile,by_rule=dict(sorted(Counter(e['rule_id'] for e in ledger if e['value'] is not None).items())),unresolved=unresolved,geometry_topology_quantity_digest=before,actual_used_fibres_distinct_from_planned_core_demand=True,mode='FROM_SURVEY')
    out['quality']=validate_package(out);validate_field_convergence(out);return out


def validate_field_convergence(package):
    schema=load_schema()
    if {k:len(v) for k,v in package['schema'].items()}!=COUNTS or package['schema']!=schema:raise ValueError('DESIGN_OFFICIAL_FIELDS')
    validate_package(package);rows={(layer,r['properties']['CODE']):r for layer,items in package['layers'].items() for r in items};seen=set()
    if package.get('field_convergence',{}).get('geometry_topology_quantity_digest')!=_protected(package):raise ValueError('DESIGN_FIELD_PROTECTED_DIGEST')
    for (layer,field),allowed in _domains(package['field_convergence']['value_domain_profile']).items():
        for row in package['layers'][layer]:
            value=row['properties'][field]
            if value is not None and str(value) not in allowed:raise ValueError('DESIGN_FIELD_DOMAIN:'+layer+'.'+field)
    config=Path(__file__).resolve().parents[2]/'config';domains={'CABLE.TYPE_CABLE':'l_cable_type.csv','BOITE.TYPE_STRUCTURE':'l_boite_type_structure.csv','INFRASTRUCTURE.TYPE_LOG':'l_type_log.csv','SITE.TYPE':'l_site_type.csv'}
    for key,name in domains.items():
        layer,field=key.split('.');allowed={line.split(';')[-1] for line in (config/'value_domains'/name).read_text(encoding='utf-8-sig').splitlines() if line}
        for r in package['layers'][layer]:
            value=r['properties'][field]
            if value is not None and value not in allowed:raise ValueError('DESIGN_FIELD_DOMAIN:'+key)
    for e in package['field_evidence']:
        key=e['layer'],e['code'],e['field']
        if key in seen or rows[key[:2]]['properties'][key[2]]!=e['value'] or not e.get('rule_id'):raise ValueError('DESIGN_FIELD_EVIDENCE_BINDING')
        seen.add(key)
    if len(seen)!=sum(len(r['properties']) for r in rows.values()):raise ValueError('DESIGN_FIELD_EVIDENCE_COVERAGE')
    for r in package['layers']['CABLE']:
        p=r['properties']
        if p['NB_FIBRE_UTIL'] is not None and p['NB_FIBRE_DISP'] is not None and p['NB_FIBRE_UTIL']+p['NB_FIBRE_DISP']!=p['CAPACITE']:raise ValueError('DESIGN_FIBRE_COUNT_CONSERVATION')
    for layer in ['BOITE','CABLE']:
        for r in package['layers'][layer]:
            owner=r['properties']['REF_PM']
            if owner is not None and (('SITE',owner) not in rows or rows['SITE',owner]['properties']['TYPE']!='PM'):raise ValueError('DESIGN_PM_REFERENCE')
    expected,_=_expected_topology_fields(package)
    for (layer,code,field),value in expected.items():
        if rows[layer,code]['properties'][field]!=value:raise ValueError('DESIGN_TOPOLOGY_FIELD:'+layer+'.'+field)
    return dict(status='PASS',official_field_counts=COUNTS,evidence_records=len(seen),no_geometry_topology_or_quantity_changes=True)
