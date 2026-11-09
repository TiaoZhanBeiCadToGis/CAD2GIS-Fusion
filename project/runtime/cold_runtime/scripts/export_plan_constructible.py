"""Export aligned routes and justified access facilities as a fresh transaction.

The G54 parent supplies immutable optical identities and source facts, not a
proof of the new geometry. Alignment and facility independent proofs belong to
the caller's pinned delivery gate; this adapter does not manufacture them.
"""
from collections import defaultdict
from copy import deepcopy
from pathlib import Path
import hashlib
import json

from pyproj import Transformer
from shapely.geometry import shape, mapping
from shapely.ops import transform

from cad2gis.design.design_field_convergence import enrich_design_fields, validate_field_convergence
from cad2gis.design.eight_layer_output import _line_geometry, validate_package
from cad2gis.scene.models import fingerprint
from scripts.export_plan_ptech import complete_package


def _read(path):
    return json.loads(Path(path).read_text(encoding='utf8'))


def _ancestor(key, arcs, models, pm):
    """Stop at the nearest ancestor that actually exists in this parent."""
    seen=set();chain=[]
    while key not in seen:
        seen.add(key);chain.append(key)
        matches=[m for m in models if m['model_id']==key and m.get('pm',pm)==pm]
        if len(matches)==1:return matches[0]['code'],key,chain
        if len(matches)>1:raise ValueError('CONSTRUCTIBLE_AMBIGUOUS_OPTICAL_ANCESTRY')
        if key not in arcs or not arcs[key].get('alignment_parent_arc'):break
        key=arcs[key]['alignment_parent_arc']
    raise ValueError('CONSTRUCTIBLE_OPTICAL_ANCESTRY:'+str(chain))


def package_from_constructible(parent_package, aligned_case_path, physical, profile, inventory, boundary):
    """Rebuild routes and physical eight layers, preserving optical identities.

    ``aligned_case_path`` contains static-catalog.json, transport.json and
    pm-1/pm-2 catalog.json + result.json. Recursive alignment_parent_arc lineage
    maps selected arcs back to the parent's immutable CABLE model IDs.
    """
    validate_field_convergence(parent_package)
    case=Path(aligned_case_path)
    files=[case/'static-catalog.json',case/'transport.json']
    files += [case/f'pm-{j}'/name for j in (1,2) for name in ('catalog.json','result.json')]
    pins={str(path.resolve()):hashlib.sha256(path.read_bytes()).hexdigest() for path in files}
    base,transport=map(_read,files[:2]);metric=base['metric_crs']
    if physical.get('metric_crs',physical.get('source_metric_crs'))!=metric:
        raise ValueError('CONSTRUCTIBLE_METRIC_CRS')
    to_output=Transformer.from_crs(metric,parent_package['crs'],always_xy=True).transform
    to_metric=Transformer.from_crs(parent_package['crs'],metric,always_xy=True).transform
    p=deepcopy(parent_package);p.pop('field_convergence');p.pop('quality',None)
    p.pop('identity_normalization',None);p.pop('physical_design',None);p.pop('facade_design',None)
    p.pop('service_zone_design',None)
    for layer in ('ZPM','ZNRO'):
        p['layers'][layer]=[];p['absence_reasons'][layer]='REBUILT_FROM_EXPLICIT_SOURCE_BOUNDARY'
    p['relationships']['model_codes']=[m for m in p['relationships']['model_codes'] if m['layer'] not in {'INFRASTRUCTURE','ZPM','ZNRO'}]
    models=[m for m in p['relationships']['model_codes'] if m['layer']=='CABLE']
    cables={r['properties']['CODE']:r for r in p['layers']['CABLE']}
    devices={r['properties']['CODE']:r for layer in ('SITE','BOITE') for r in p['layers'][layer]}
    routes={};lineage=[]
    for j in (1,2):
        catalog=_read(case/f'pm-{j}/catalog.json');result=_read(case/f'pm-{j}/result.json')
        if catalog['metric_crs']!=metric:raise ValueError('CONSTRUCTIBLE_DISTRICT_CRS')
        arcs={a['arc_id']:a for a in catalog['problem']['arcs']}
        points={k:shape(v) for k,v in catalog['points'].items()}
        geoms={k:shape(v) for k,v in catalog['geometries'].items()}
        for key in result['solution']['cables']:
            if key not in arcs:raise ValueError('CONSTRUCTIBLE_SELECTED_ARC_MISSING')
            arc=arcs[key];code,ancestor,chain=_ancestor(key,arcs,models,j)
            if code in routes:raise ValueError('CONSTRUCTIBLE_DUPLICATE_OPTICAL_ROUTE')
            geom=_line_geometry(catalog['problem'],points,geoms,arc)
            routes[code]=(geom,[] if geom is None else list(arc['carriers']))
            lineage.append(dict(cable_code=code,aligned_arc=key,alignment_parent_arc=ancestor,
                ancestry=chain,pm=j,original_model_id=ancestor))
    points={k:shape(v) for k,v in base['points'].items()}
    geoms={k:shape(v) for k,v in base['geometries'].items()}
    for index,segment in enumerate(transport['segments']):
        a,b=points[segment['from_node']],points[segment['to_node']]
        matches=[code for code,row in cables.items() if code not in routes
            and row['properties']['TYPE_CABLE']=='TRANSPORT'
            and transform(to_metric,shape(devices[row['properties']['ORIGINE']]['geometry'])).distance(a)<=1e-4
            and transform(to_metric,shape(devices[row['properties']['EXTREMITE']]['geometry'])).distance(b)<=1e-4]
        if len(matches)!=1:raise ValueError('CONSTRUCTIBLE_TRANSPORT_ENDPOINT_BINDING')
        code=matches[0]
        routes[code]=(_line_geometry(base['problem'],points,geoms,segment),list(segment['carriers']))
        lineage.append(dict(cable_code=code,transport_segment=index,
            original_model_id=next(m['model_id'] for m in models if m['code']==code)))
    if set(routes)!=set(cables):raise ValueError('CONSTRUCTIBLE_FULL_OPTICAL_COVERAGE')
    selected=sorted({key for _,keys in routes.values() for key in keys})
    carrier_index={r['carrier_id']:r for r in base['problem']['carriers']}
    codes={key:f'RAW-G56-{index:04d}' for index,key in enumerate(selected,1)}
    p['layers']['INFRASTRUCTURE']=[]
    for key in selected:
        if key not in carrier_index or key not in geoms:raise ValueError('CONSTRUCTIBLE_SELECTED_CARRIER')
        g=geoms[key]
        if abs(carrier_index[key]['length_m']-g.length)>1e-4:raise ValueError('CONSTRUCTIBLE_CARRIER_LENGTH')
        props=dict.fromkeys(p['schema']['INFRASTRUCTURE']);props.update(CODE=codes[key],NOM=codes[key],
            TYPE='SOUTERRAIN',LONGUEUR=g.length,STATUT='EN PROJET',COMMENT='ALIGNED_SOURCE_CARRIER;PROPOSAL')
        p['layers']['INFRASTRUCTURE'].append(dict(geometry=mapping(transform(to_output,g)),properties=props))
        p['relationships']['model_codes'].append(dict(layer='INFRASTRUCTURE',code=codes[key],model_id=key,identity_basis='PROPOSED_ALIGNED_CARRIER'))
    p['relationships']['cable_infrastructure']=[]
    p['relationships'].pop('cable_installation_segments',None)
    changed=[]
    for code,(g,keys) in routes.items():
        row=cables[code];old_geom=deepcopy(row['geometry']);props=row['properties']
        if (g is None)!=(old_geom is None):raise ValueError('CONSTRUCTIBLE_INDOOR_MEASUREMENT_SCOPE')
        if g is not None:
            output=mapping(transform(to_output,g));xy=list(output['coordinates'])
            # Preserve exact source/device endpoints through projected roundoff.
            for offset,field in [(0,'ORIGINE'),(-1,'EXTREMITE')]:
                actual=shape(devices[props[field]]['geometry'])
                expected=transform(to_metric,actual)
                endpoint=shape({'type':'Point','coordinates':g.coords[offset]})
                if endpoint.distance(expected)>1e-4:raise ValueError('CONSTRUCTIBLE_OPTICAL_ENDPOINT_CHANGED')
                xy[offset]=actual.coords[0]
            output['coordinates']=xy;row['geometry']=output;props['LONGUEUR']=g.length
            if row['geometry']!=old_geom:changed.append(code)
        p['association_expectations']['cable_paths'][code]=[codes[k] for k in keys]
        props['CODE_INFRA']=codes[keys[0]] if len(keys)==1 else None
        for order,key in enumerate(keys):
            p['relationships']['cable_infrastructure'].append(dict(cable_code=code,
                infrastructure_code=codes[key],order=order,installation_confirmed=False))
    evidence={(e['layer'],e['code'],e['field']):e for e in parent_package['field_evidence']}
    p['field_evidence']=[]
    for layer,rows in p['layers'].items():
        for row in rows:
            for field,value in row['properties'].items():
                old=evidence.get((layer,row['properties']['CODE'],field))
                if old is not None and old['value']==value:p['field_evidence'].append(deepcopy(old))
                else:p['field_evidence'].append(dict(layer=layer,code=row['properties']['CODE'],field=field,
                    value=value,basis='MISSING' if value is None else 'GENERATED_DESIGN',
                    rule_id='ALIGNED_CONSTRUCTIBLE_ROUTE',source_refs=['ALIGNED_CASE:'+fingerprint(pins)],
                    confidence=.7 if value is not None else 0.,scope='OBJECT',review_status='UNCONFIRMED_DESIGN'))
    p=enrich_design_fields(p,profile)
    intermediate_digest=fingerprint(p)
    result,audit=complete_package(p,physical,profile,boundary,inventory,expected_policy=physical['policy'])
    for layer in ('SITE','IMB','BOITE'):
        # CODE_PTC is updated to the new independently designed support identity.
        before=deepcopy(parent_package['layers'][layer]);after=deepcopy(result['layers'][layer])
        if layer=='BOITE':
            for row in before+after:row['properties'].pop('CODE_PTC',None)
        if before!=after:raise ValueError('CONSTRUCTIBLE_FIXED_SOURCE_OR_DEVICE_CHANGED:'+layer)
    old_cables={r['properties']['CODE']:r['properties'] for r in parent_package['layers']['CABLE']}
    if set(old_cables)!={r['properties']['CODE'] for r in result['layers']['CABLE']}:
        raise ValueError('CONSTRUCTIBLE_OPTICAL_IDENTITIES_CHANGED')
    for row in result['layers']['CABLE']:
        if any(value!=old_cables[row['properties']['CODE']][field] for field,value in row['properties'].items()
               if field not in {'LONGUEUR','CODE_INFRA'}):
            raise ValueError('CONSTRUCTIBLE_OPTICAL_TOPOLOGY_CORE_EQUIPMENT_CHANGED')
    result['physical_design'].update(facility_placement_justifications={key:deepcopy(row.get('placement_justifications',[]))
        for key,row in physical['points'].items()},facility_design=deepcopy(physical.get('facility_design',{})),
        removed_point_audit=deepcopy(physical.get('removed_point_audit',{})),
        old_geometry_proof_applicable=False,alignment_parent_package_digest=fingerprint(parent_package))
    audit.update(old_geometry_proof_applicable=False,independent_alignment_verification_required=True,
        independent_constructible_verification_required=True,alignment_lineage=lineage,
        alignment_source_pins=pins,selected_carriers=selected,changed_cable_codes=changed,
        intermediate_optical_package_digest=intermediate_digest,
        parent_package_digest=fingerprint(parent_package),optical_topology_core_equipment_preserved=True)
    if any(hashlib.sha256(Path(path).read_bytes()).hexdigest()!=digest for path,digest in pins.items()):
        raise ValueError('CONSTRUCTIBLE_ALIGNMENT_INPUT_CHANGED')
    validate_field_convergence(result);validate_package(result)
    return result,audit
