"""An explicit building-mount simulation, distinct from surveyed installation.

Owned building polygons establish candidate context. The separately declared
scenario assumes a small building junction/attachment and feasible entrance
transition; proximity itself establishes neither ownership nor permission.
Routes, optical connections and formal IMB assignments are never changed.
"""
from collections import Counter
from collections.abc import Mapping
from copy import deepcopy
import math
import re

from shapely.geometry import shape

from .design_field_convergence import enrich_design_fields, validate_field_convergence
from .design_service_zones import validate_service_zones
from .boite_support_semantics import validate_boite_support_semantics
from .template_design_identity import remap_design_references
from ..scene.models import fingerprint


def _g(value):
    if isinstance(value, Mapping):return shape(value.get('geometry',value))
    return value


def _positive(value,name):
    if isinstance(value,bool) or not math.isfinite(float(value)) or float(value)<=0:
        raise ValueError('BUILDING_CONTEXT_'+name)
    return float(value)


def propose_building_support_context(physical, roofs, building_points, *, pavement=None,
        protected_point_ids=(), max_offset_m=1., near_tie_m=.1):
    """Return a candidate and decision ledger; no source or geometry is edited.

    Building points are keyed by formal IMB CODE. Roof ownership is the complete
    set of these points covered by the polygon, not a nearest-building guess.
    """
    offset=_positive(max_offset_m,'OFFSET');tie=_positive(near_tie_m,'NEAR_TIE')
    buildings={str(code):_g(value) for code,value in building_points.items()}
    owned={}
    for identifier,value in roofs.items():
        roof=_g(value)
        if roof.geom_type!='Polygon' or roof.is_empty or not roof.is_valid:raise ValueError('BUILDING_CONTEXT_ROOF')
        owners=sorted(code for code,point in buildings.items() if roof.covers(point))
        if owners:owned[str(identifier)]=(roof,owners)
    road=_g(pavement) if pavement is not None else None
    out=deepcopy(physical);decisions={};converted=[];protected=set(protected_point_ids)
    for identifier,row in physical['points'].items():
        if row['type']!='CHAMBRE':continue
        point=_g(row['geometry']);reasons=row.get('reasons',[]);justifications=row.get('placement_justifications',[])
        record=dict(point_id=identifier,prior_type='CHAMBRE',source_reasons=deepcopy(reasons),
            source_placement_justifications=deepcopy(justifications))
        if identifier in protected:decision='RETAIN_SITE_SUPPORT'
        elif 'PULLING_SPAN' in reasons or 'DECLARED_PULLING_ACCESS' in justifications:decision='RETAIN_PULLING_ACCESS'
        elif any('ROAD' in str(reason) and any(token in str(reason) for token in ('CROSS','ACCESS','INSPECT')) for reason in reasons):decision='RETAIN_ROAD_ACCESS_REQUIREMENT'
        elif road is not None and point.distance(road)<=1e-4:decision='RETAIN_PAVED_ROAD_ACCESS'
        elif not owned:decision='RETAIN_NO_EXPLICIT_OWNED_ROOF'
        else:
            distances=sorted((point.distance(roof),key) for key,(roof,_) in owned.items())
            distance,key=distances[0];record.update(nearest_owned_roof_id=key,distance_to_roof_m=distance,
                owner_imb_codes=owned[key][1],second_nearest_distance_m=distances[1][0] if len(distances)>1 else None)
            if distance>offset:decision='RETAIN_OUTSIDE_BUILDING_CONTEXT'
            elif len(distances)>1 and distances[1][0]-distance<=tie:decision='REVIEW_AMBIGUOUS_NEAREST_OWNED_ROOF'
            else:
                decision='PROPOSE_SMALL_BUILDING_MOUNT';converted.append(identifier)
                context=dict(roof_id=key,owner_imb_codes=owned[key][1],distance_to_roof_m=distance,
                    point_context='INSIDE_OWNED_BUILDING' if owned[key][0].covers(point) else 'NEAR_OWNED_BUILDING_ENTRANCE_PROXY',
                    basis='USER_AUTHORIZED_BUILDING_MOUNT_SCENARIO',installation_confirmed=False,
                    permission_confirmed=False,ground_to_building_transition_feasible='ASSUMED',
                    small_mount_price_basis='150MAD_RESEARCH_ALLOWANCE_NOT_CERTIFIED_INSTALLATION')
                out['points'][identifier].update(type='IMMEUBLE',unit_cost=150.,building_context=context,
                    installation_confirmed=False,construction_grade=False,
                    type_basis='PROPOSED_BUILDING_JUNCTION_OR_ATTACHMENT',prior_point_type='CHAMBRE')
                record['proposed_context']=deepcopy(context)
        record['decision']=decision;decisions[identifier]=record
    audit=dict(status='PROPOSED_BUILDING_CONTEXT_SCENARIO',converted_point_ids=sorted(converted),
        converted_count=len(converted),decisions=decisions,owned_roof_count=len(owned),
        max_offset_m=offset,near_tie_m=tie,geometry_tolerance_m=1e-4,
        protected_point_ids=sorted(protected),proximity_is_candidate_evidence_only=True,
        scenario_assumption='SMALL_BUILDING_MOUNT_AND_ENTRANCE_TRANSITION_ASSUMED_FEASIBLE',
        formal_imb_ownership_reassigned=False,geometry_moved=False,permission_confirmed=False,
        installation_confirmed=False,construction_grade=False)
    counts=Counter(row['type'] for row in out['points'].values())
    prices={'CHAMBRE':6000.,'IMMEUBLE':150.,'ANCRAGE FACADE':100.}
    for row in out['points'].values():
        if row['type'] not in prices:raise ValueError('BUILDING_CONTEXT_POINT_TYPE')
        if abs(float(row.get('unit_cost',prices[row['type']]))-prices[row['type']])>1e-8:
            raise ValueError('BUILDING_CONTEXT_DECLARED_UNIT_PRICE')
    out['counts']=dict(counts);out['cost']['technical_points']=sum(prices[row['type']] for row in out['points'].values())
    out['policy'].update(chamber_each=6000.,building_entry_each=150.,facade_each=100.,
        building_mount_scenario=True,building_context_max_offset_m=offset,building_context_near_tie_m=tie)
    out.update(status='PROPOSED_BUILDING_CONTEXT_SCENARIO',permission_confirmed=False,
        construction_grade=False,optical_splices_created=False,building_support_context=deepcopy(audit))
    return out,audit


def apply_building_support_context_package(parent, parent_physical, candidate, context_audit, profile, *, reserved_codes=()):
    """Apply verified scenario types/references while retaining business IDs.

    A BPE on a promoted point is deliberately proposed as a building-mounted
    junction box; its TYPE stays BPE. Other BOITE installation modes stay as-is.
    """
    validate_field_convergence(parent)
    if candidate['links']!=parent_physical['links'] or set(candidate['points'])!=set(parent_physical['points']):
        raise ValueError('BUILDING_CONTEXT_PHYSICAL_TOPOLOGY_CHANGED')
    for key,row in candidate['points'].items():
        if row['geometry']!=parent_physical['points'][key]['geometry']:raise ValueError('BUILDING_CONTEXT_GEOMETRY_MOVED')
    models={r['model_id']:r['code'] for r in parent['relationships']['model_codes'] if r['layer']=='PTECH'}
    changed=set(context_audit['converted_point_ids'])
    if {key for key,row in candidate['points'].items() if row['type']!=parent_physical['points'][key]['type']}!=changed:
        raise ValueError('BUILDING_CONTEXT_CHANGED_POINT_BINDING')
    used=set(reserved_codes)|{r['properties']['CODE'] for rows in parent['layers'].values() for r in rows}
    numeric={int(match[1]) for code in used if (match:=re.fullmatch(r'UNF-IMM-(\d{3,4})',code))}
    code_map={};serial=1;bycode={r['properties']['CODE']:r for r in parent['layers']['PTECH']}
    for key in sorted(changed):
        code=models[key]
        if bycode[code]['properties']['PROPRIETAIRE']!='UNIFIBER':raise ValueError('BUILDING_CONTEXT_NAMING_OWNER')
        if parent_physical['points'][key]['type']!='CHAMBRE' or candidate['points'][key]['type']!='IMMEUBLE':
            raise ValueError('BUILDING_CONTEXT_PROPOSED_TYPE')
        while serial in numeric or f'UNF-IMM-{serial:04d}' in used:serial+=1
        if serial>9999:raise ValueError('BUILDING_CONTEXT_SERIAL_EXHAUSTED')
        new=f'UNF-IMM-{serial:04d}';code_map[code]=new;used.add(new);numeric.add(serial)
    p=remap_design_references(parent,code_map);p.pop('field_convergence');p.pop('quality',None)
    p.pop('identity_normalization',None)
    target_codes=set(code_map.values());old_evidence={(e['layer'],e['code'],e['field']):e for e in p['field_evidence']}
    for row in p['layers']['PTECH']:
        if row['properties']['CODE'] in target_codes:
            row['properties'].update(TYPE='IMMEUBLE',NATURE='AUTRE',NOM=row['properties']['CODE'],
                COMMENT='PROPOSED_BUILDING_MOUNT;CONTEXT_ASSUMED')
    mounted=[]
    for row in p['layers']['BOITE']:
        props=row['properties']
        if props['CODE_PTC'] in target_codes and props['TYPE']=='BPE':
            props['MODE_POSE']='IMMEUBLE';mounted.append(props['CODE'])
    digest=fingerprint(candidate);p['field_evidence']=[]
    for layer,rows in p['layers'].items():
        for row in rows:
            for field,value in row['properties'].items():
                old=old_evidence.get((layer,row['properties']['CODE'],field))
                changed_identity=layer=='PTECH' and row['properties']['CODE'] in target_codes and field in {'CODE','NOM'}
                changed_reference=(layer=='BOITE' and field=='CODE_PTC' and value in target_codes) or (layer=='INFRASTRUCTURE' and field in {'ORIGINE','EXTREMITE'} and value in target_codes)
                if old is not None and old['value']==value and not changed_identity and not changed_reference:p['field_evidence'].append(deepcopy(old))
                else:p['field_evidence'].append(dict(layer=layer,code=row['properties']['CODE'],field=field,value=value,
                    raw_value=old.get('value') if old else None,basis='MISSING' if value is None else 'GENERATED_DESIGN',
                    rule_id='USER_AUTHORIZED_SMALL_BUILDING_MOUNT_CONTEXT',source_refs=['BUILDING_CONTEXT:'+digest],
                    confidence=.45 if value is not None else 0.,scope='OBJECT',review_status='ASSUMED_SCENARIO_NOT_SURVEYED'))
    p.setdefault('physical_design',dict(metric_crs=candidate.get('metric_crs'))).update(counts=deepcopy(candidate['counts']),cost=deepcopy(candidate['cost']),
        policy=deepcopy(candidate['policy']),building_support_context=deepcopy(context_audit),
        parent_type_policy_applicable=False,permission_confirmed=False,construction_grade=False)
    p['building_support_context']=dict(candidate_digest=digest,parent_package_digest=fingerprint(parent),
        code_map=deepcopy(code_map),scenario=deepcopy(context_audit),building_mounted_bpe_codes=mounted,
        box_type_and_support_type_are_independent=True,small_mount_price_is_research_allowance=True,
        unchanged_routes_do_not_imply_confirmed_installation=True)
    p=enrich_design_fields(p,profile)
    for layer in ('SITE','IMB','CABLE','ZPM','ZNRO'):
        if p['layers'][layer]!=parent['layers'][layer]:raise ValueError('BUILDING_CONTEXT_FIXED_LAYER_CHANGED:'+layer)
    for layer in ('BOITE','INFRASTRUCTURE'):
        before={r['properties']['CODE']:r for r in parent['layers'][layer]}
        for row in p['layers'][layer]:
            original=before[row['properties']['CODE']]
            if row['geometry']!=original['geometry']:raise ValueError('BUILDING_CONTEXT_ROUTE_OR_BOX_MOVED')
            allowed={'CODE_PTC','MODE_POSE'} if layer=='BOITE' else {'ORIGINE','EXTREMITE'}
            if any(value!=original['properties'][field] for field,value in row['properties'].items() if field not in allowed):
                raise ValueError('BUILDING_CONTEXT_BUSINESS_FACT_CHANGED')
    validate_field_convergence(p);validate_service_zones(p);support=validate_boite_support_semantics(p)
    audit=dict(status='PASS',code_map=code_map,converted_count=len(changed),building_mounted_bpe_codes=mounted,
        source_site_imb_preserved=True,routes_and_modes_unchanged=True,box_type_unchanged=True,
        context_assumption_not_surveyed=True,permission_confirmed=False,construction_grade=False,
        independent_building_context_verification_required=True,boite_support=support)
    return p,audit
