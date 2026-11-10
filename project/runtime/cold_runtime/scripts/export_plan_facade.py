"""Export a separately verified facade proposal without reusing optical proof.

This transaction preserves optical identities, topology, demand and equipment.
Physical geometry is explicitly replaced, so the parent geometry proof is only
provenance. Callers must independently verify the candidate before delivery.
"""
from collections import Counter, defaultdict
from copy import deepcopy

from pyproj import Transformer
from shapely.geometry import LineString, Point, mapping, shape
from shapely.ops import transform, unary_union

from cad2gis.design.design_field_convergence import enrich_design_fields, validate_field_convergence
from cad2gis.design.design_service_zones import validate_service_zones
from cad2gis.design.eight_layer_output import validate_package
from cad2gis.design.template_design_identity import normalize_design_identities
from cad2gis.scene.models import fingerprint
from scripts.export_plan_ptech import _carrier_path, _unique_support

TOLERANCE = 1e-4
MODES = {'SOUTERRAIN', 'FACADE', 'COLONNE MONTANTE'}


def _g(value):
    return shape(value) if isinstance(value, dict) else value


def _mode(link):
    value=link.get('mode')
    if value not in MODES:raise ValueError('FACADE_INSTALLATION_MODE')
    return value


def _box_mode(point_type):
    # l_bpe_mode_pose.csv stores ANCRAGE FACADE; plain FACADE belongs to
    # the cable/infra domain and must not be substituted for a BOITE mode.
    modes={'CHAMBRE':'CHAMBRE','IMMEUBLE':'IMMEUBLE','ANCRAGE FACADE':'ANCRAGE FACADE'}
    if point_type not in modes:raise ValueError('FACADE_BOITE_SUPPORT_TYPE')
    return modes[point_type]


def package_from_facade(parent_package, parent_physical, candidate, profile, source_inventory):
    """Return a fresh eight-layer package and explicit changed-geometry audit.

    Parent and candidate point/link IDs and their incidence must agree. SITE
    and building supports are immutable. Facade rights remain unconfirmed.
    """
    validate_field_convergence(parent_package)
    validate_service_zones(parent_package)
    old_points=parent_physical['points'];points=candidate['points']
    old_links={r['link_id']:r for r in parent_physical['links']}
    links={r['link_id']:r for r in candidate['links']}
    if (set(old_points)!=set(points) or set(old_links)!=set(links)
            or len(links)!=len(candidate['links'])):
        raise ValueError('FACADE_PHYSICAL_IDENTITY')
    metric=parent_physical.get('metric_crs',parent_physical.get('source_metric_crs'))
    if not metric or candidate.get('metric_crs',candidate.get('source_metric_crs'))!=metric:
        raise ValueError('FACADE_METRIC_CRS')
    to_metric=Transformer.from_crs(parent_package['crs'],metric,always_xy=True).transform
    to_output=Transformer.from_crs(metric,parent_package['crs'],always_xy=True).transform
    for row in parent_package['layers']['SITE']+parent_package['layers']['IMB']:
        key=_unique_support(transform(to_metric,shape(row['geometry'])),old_points)
        if (_g(points[key]['geometry']).distance(_g(old_points[key]['geometry']))>1e-9
                or points[key]['type']!=old_points[key]['type']):
            raise ValueError('FACADE_IMMUTABLE_SITE_OR_BUILDING_SUPPORT')
    for key,link in links.items():
        old=old_links[key]
        if (link['from_id'],link['to_id'])!=(old['from_id'],old['to_id']):
            raise ValueError('FACADE_LINK_INCIDENCE')
        g=_g(link['geometry'])
        if g.geom_type!='LineString' or g.is_empty or not g.is_valid:
            raise ValueError('FACADE_LINK_GEOMETRY')
        for field,xy in [('from_id',g.coords[0]),('to_id',g.coords[-1])]:
            if Point(xy).distance(_g(points[link[field]]['geometry']))>TOLERANCE:
                raise ValueError('FACADE_LINK_ENDPOINT')
        if abs(link['length_m']-g.length)>TOLERANCE:raise ValueError('FACADE_LINK_LENGTH')
        _mode(link)
    p=deepcopy(parent_package)
    parent_convergence=p.pop('field_convergence');p.pop('quality',None);p.pop('identity_normalization',None)
    models={(r['layer'],r['model_id']):r['code'] for r in p['relationships']['model_codes']}
    point_codes={key:models['PTECH',key] for key in points}
    link_codes={key:models['INFRASTRUCTURE',key] for key in links}
    if len(point_codes)!=len(p['layers']['PTECH']) or len(link_codes)!=len(p['layers']['INFRASTRUCTURE']):
        raise ValueError('FACADE_MODEL_BINDING')
    old_evidence={(e['layer'],e['code'],e['field']):e for e in p['field_evidence']}
    boxes={r['properties']['CODE']:r for r in p['layers']['BOITE']}
    mounts=defaultdict(list)
    for code,row in boxes.items():
        key=_unique_support(transform(to_metric,shape(row['geometry'])),old_points)
        mounts[key].append(code)
        moved=_g(points[key]['geometry']).distance(_g(old_points[key]['geometry']))>1e-9
        retyped=points[key]['type']!=old_points[key]['type']
        row['properties']['CODE_PTC']=point_codes[key]
        if moved:
            g=transform(to_output,_g(points[key]['geometry']));row['geometry']=mapping(g)
            row['properties'].update(X=g.x,Y=g.y)
        if moved or retyped:row['properties']['MODE_POSE']=_box_mode(points[key]['type'])
    by_code={r['properties']['CODE']:r for r in p['layers']['PTECH']}
    for key,code in point_codes.items():
        row=by_code[code];kind=points[key]['type']
        if kind not in {'CHAMBRE','IMMEUBLE','ANCRAGE FACADE'}:raise ValueError('FACADE_POINT_TYPE')
        g=transform(to_output,_g(points[key]['geometry']));row['geometry']=mapping(g)
        row['properties'].update(TYPE=kind,NATURE='L2T' if kind=='CHAMBRE' else 'AUTRE',
            NB_BOITIERS=len(mounts[key]),X=g.x,Y=g.y,
            COMMENT='PROPOSED;FACADE_RIGHTS_UNCONFIRMED' if kind=='ANCRAGE FACADE' else 'PROPOSED;PHYSICAL_ACCESS')
    by_code={r['properties']['CODE']:r for r in p['layers']['INFRASTRUCTURE']}
    for key,code in link_codes.items():
        row=by_code[code];link=links[key];mode=_mode(link);g=_g(link['geometry'])
        row['geometry']=mapping(transform(to_output,g))
        row['properties'].update(ORIGINE=point_codes[link['from_id']],EXTREMITE=point_codes[link['to_id']],
            TYPE=mode,LONGUEUR=g.length,COMPOSITION='2WAY' if mode=='SOUTERRAIN' else None,
            COMMENT='PROPOSED;INSTALLATION_AND_RIGHTS_UNCONFIRMED')
    p['relationships']['boite_support']=[dict(boite_code=code,ptech_code=point_codes[key],
        basis='GENERATED_DESIGN',installation_confirmed=False) for key,codes in sorted(mounts.items()) for code in sorted(codes)]
    p['relationships']['cable_infrastructure']=[]
    p['relationships']['cable_installation_segments']=[]
    paths={};changed=[];devices={r['properties']['CODE']:r for layer in ('SITE','BOITE') for r in p['layers'][layer]}
    for row in p['layers']['CABLE']:
        props=row['properties'];code=props['CODE']
        if row['geometry'] is None:paths[code]=[];continue
        old_cable=transform(to_metric,shape(row['geometry']))
        keys=_carrier_path(old_cable,list(old_links.values()),old_points)
        first=old_links[keys[0]]
        start=min((first['from_id'],first['to_id']),key=lambda k:_g(old_points[k]['geometry']).distance(Point(old_cable.coords[0])))
        coords=[];cursor=start
        for order,key in enumerate(keys):
            link=links[key];g=_g(link['geometry']);xy=list(g.coords)
            if link['from_id']==cursor:cursor=link['to_id']
            elif link['to_id']==cursor:cursor=link['from_id'];xy.reverse()
            else:raise ValueError('FACADE_CABLE_PATH_INCIDENCE')
            if coords and Point(coords[-1]).distance(Point(xy[0]))>TOLERANCE:
                raise ValueError('FACADE_CABLE_PATH_GAP')
            coords.extend(xy if not coords else xy[1:])
            relation=dict(cable_code=code,infrastructure_code=link_codes[key],order=order,
                physical_link_id=key,source_carriers=deepcopy(link.get('source_carriers',[])),installation_confirmed=False)
            p['relationships']['cable_infrastructure'].append(relation)
            p['relationships']['cable_installation_segments'].append(dict(**relation,
                mode=_mode(link),length_m=g.length,permitted=False,facade_roof_id=link.get('facade_roof_id')))
        new_line=LineString(coords);output=transform(to_output,new_line);xy=list(output.coords)
        # Retain exact source/device endpoint coordinates through CRS roundtrips.
        xy[0]=shape(devices[props['ORIGINE']]['geometry']).coords[0]
        xy[-1]=shape(devices[props['EXTREMITE']]['geometry']).coords[0]
        row['geometry']=mapping(LineString(xy));props['LONGUEUR']=new_line.length
        modes={_mode(links[k]) for k in keys};props['MODE_POSE']=next(iter(modes)) if len(modes)==1 else None
        paths[code]=[link_codes[k] for k in keys];props['CODE_INFRA']=paths[code][0] if len(keys)==1 else None
        if not old_cable.equals_exact(new_line,TOLERANCE):changed.append(code)
    p['association_expectations']['cable_paths']=paths
    digest=fingerprint(candidate)
    p['field_evidence']=[]
    for layer,rows in p['layers'].items():
        for row in rows:
            for field,value in row['properties'].items():
                old=old_evidence.get((layer,row['properties']['CODE'],field))
                if old is not None and old['value']==value:p['field_evidence'].append(deepcopy(old))
                else:p['field_evidence'].append(dict(layer=layer,code=row['properties']['CODE'],field=field,value=value,
                    basis='MISSING' if value is None else 'GENERATED_DESIGN',rule_id='FACADE_ROUTING_PROPOSAL',
                    source_refs=['FACADE_CANDIDATE:'+digest],confidence=.7 if value is not None else 0.,
                    scope='OBJECT',review_status='UNCONFIRMED_DESIGN'))
    p['physical_design']=dict(basis='GENERATED_DESIGN_DRAFT',metric_crs=metric,
        counts=dict(Counter(r['type'] for r in points.values())),candidate_digest=digest,
        civil_m=unary_union([_g(r['geometry']) for r in links.values()]).length,
        length_by_mode_m={mode:sum(_g(link['geometry']).length for link in links.values() if _mode(link)==mode)
                          for mode in sorted(MODES)},
        link_lineage={link_codes[key]:dict(model_id=key,source_carriers=deepcopy(link.get('source_carriers',[])),
                        mode=_mode(link),facade_roof_id=link.get('facade_roof_id'),permitted=False)
                      for key,link in links.items()},
        parent_package_digest=fingerprint(parent_package),parent_field_convergence=parent_convergence,
        geometry_changed=True,parent_geometry_proof_applicable=False,
        cost=deepcopy(candidate.get('cost',{})),policy=deepcopy(candidate.get('policy',{})))
    p['facade_design']=dict(basis='GENERATED_DESIGN_DRAFT',candidate_digest=digest,
        producer_audit=deepcopy(candidate.get('facade_design',{})),permission_confirmed=False,
        construction_grade=False,optical_splices_created=False,
        service_zones_retained_basis='UNCHANGED_FORMAL_OWNERSHIP_AND_SOURCE_SITE_IMB_GEOMETRY')
    p=enrich_design_fields(p,profile)
    p,identity=normalize_design_identities(p,source_profile=profile,source_codes=source_inventory)
    if p['layers']['SITE']!=parent_package['layers']['SITE'] or p['layers']['IMB']!=parent_package['layers']['IMB']:
        raise ValueError('FACADE_SOURCE_FACTS_CHANGED')
    for layer in ('CABLE','BOITE'):
        before={r['properties']['CODE']:r for r in parent_package['layers'][layer]}
        if set(before)!={r['properties']['CODE'] for r in p['layers'][layer]}:
            raise ValueError('FACADE_OPTICAL_IDENTITIES_CHANGED')
        for row in p['layers'][layer]:
            allowed={'MODE_POSE','X','Y','CODE_PTC'} if layer=='BOITE' else {'LONGUEUR','MODE_POSE','CODE_INFRA'}
            if any(value!=before[row['properties']['CODE']]['properties'][field]
                   for field,value in row['properties'].items() if field not in allowed):
                raise ValueError('FACADE_OPTICAL_TOPOLOGY_OR_EQUIPMENT_CHANGED')
    validate_field_convergence(p);zones=validate_service_zones(p);quality=validate_package(p)
    audit=dict(status='PASS',code_map=identity['code_map'],identity=identity,counts=quality['counts'],zones=zones,
        source_site_imb_preserved=True,optical_topology_preserved=True,optical_core_equipment_preserved=True,
        geometry_changed=bool(changed),changed_cable_codes=changed,parent_geometry_proof_applicable=False,
        independent_facade_verification_required=True,permissions_confirmed=False,
        parent_package_digest=fingerprint(parent_package),candidate_digest=digest)
    return p,audit
