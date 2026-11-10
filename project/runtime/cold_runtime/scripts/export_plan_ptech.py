"""Export fixed optical plans with independently designed physical technical points.

Civil supports and service zones are proposals. Source SITE/IMB facts and the
parent optical design remain bound to their independently verified records.
"""
from collections import Counter, defaultdict
from copy import deepcopy
from pathlib import Path
import argparse
import hashlib
import json
import math
import sys

WORK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WORK))

from pyproj import Transformer
from shapely.geometry import Point, mapping, shape
from shapely.ops import transform, unary_union

from cad2gis.design.design_field_convergence import enrich_design_fields, validate_field_convergence
from cad2gis.design.design_service_zones import build_service_zones, validate_service_zones
from cad2gis.design.eight_layer_output import load_schema, normalise_properties, validate_package
from cad2gis.design.template_design_identity import normalize_design_identities,remap_design_references
from cad2gis.design.technical_point_verify import verify_physical_design
from cad2gis.scene.models import fingerprint

TOLERANCE = 1e-4
DECLARED_G54_POLICY = dict(civil_per_m=340.,chamber_each=6000.,building_entry_each=150.,max_span_m=100.,turn_degrees=70.)


def _geometry(value):
    return shape(value) if isinstance(value, dict) else value


def _unique_support(point, points):
    candidates=sorted((_geometry(value['geometry']).distance(point),key) for key,value in points.items())
    if not candidates or candidates[0][0]>TOLERANCE or (len(candidates)>1 and abs(candidates[1][0]-candidates[0][0])<=1e-8):
        raise ValueError('PTECH_BOITE_UNIQUE_SUPPORT')
    return candidates[0][1]


def _carrier_path(cable, links, points, *, tolerance=TOLERANCE):
    """Order complete physical links along a cable, requiring endpoint continuity."""
    candidates = []
    for link in links:
        g = _geometry(link['geometry'])
        if cable.buffer(tolerance).covers(g):
            start, end = cable.project(Point(g.coords[0])), cable.project(Point(g.coords[-1]))
            if abs(end-start) <= tolerance and g.length > tolerance:
                raise ValueError('PTECH_CABLE_BACKTRACKING_LINK')
            candidates.append((min(start, end), max(start, end), link))
    candidates.sort(key=lambda v: (v[0], v[1], v[2]['link_id']))
    if not candidates:
        raise ValueError('PTECH_CABLE_WITHOUT_COMPLETE_PHYSICAL_LINKS')
    used = []; previous = Point(cable.coords[0]); previous_offset = 0.
    for start, end, link in candidates:
        g = _geometry(link['geometry']); a, b = Point(g.coords[0]), Point(g.coords[-1])
        if b.distance(previous) < a.distance(previous): a, b = b, a
        if previous.distance(a) > tolerance or abs(start-previous_offset) > tolerance:
            raise ValueError('PTECH_CABLE_PHYSICAL_PATH_GAP_OR_OVERLAP')
        if not any(a.distance(_geometry(points[link[k]]['geometry'])) <= tolerance for k in ('from_id','to_id')):
            raise ValueError('PTECH_CABLE_SUPPORT_ENDPOINT')
        previous = b; previous_offset = end; used.append(link['link_id'])
    if previous.distance(Point(cable.coords[-1])) > tolerance or abs(previous_offset-cable.length) > tolerance:
        raise ValueError('PTECH_CABLE_PHYSICAL_PATH_ENDPOINT')
    cover = unary_union([_geometry(v[2]['geometry']) for v in candidates])
    if not cover.buffer(tolerance).covers(cable):
        raise ValueError('PTECH_CABLE_PHYSICAL_PATH_COVERAGE')
    return used


def complete_package(parent_package, physical, profile, boundary, source_inventory, *, expected_policy=None):
    """Return ``(package, audit)``; ``audit['code_map']`` remaps external ledgers.

    ``physical`` is design_technical_network's PASS result with metric_crs and
    GeoJSON (or Shapely) point/link geometries. ``boundary`` is an explicit
    geometry/crs/basis/source_refs descriptor. No parent optical rows move.
    """
    validate_field_convergence(parent_package)
    if physical.get('status') != 'PASS' or physical.get('optical_splices_created') is not False:
        raise ValueError('PTECH_PHYSICAL_DESIGN_PASS_REQUIRED')
    metric_crs = physical.get('metric_crs', physical.get('source_metric_crs'))
    if not metric_crs:
        raise ValueError('PTECH_METRIC_CRS_REQUIRED')
    points = physical['points']; links = physical['links']
    if not points or not links:
        raise ValueError('PTECH_PHYSICAL_NETWORK_REQUIRED')
    if len({r['link_id'] for r in links}) != len(links):
        raise ValueError('PTECH_DUPLICATE_LINK_ID')
    serial_physical = deepcopy(physical)
    for value in serial_physical['points'].values(): value['geometry'] = mapping(_geometry(value['geometry']))
    for value in serial_physical['links']: value['geometry'] = mapping(_geometry(value['geometry']))
    physical_digest = fingerprint(serial_physical)
    p = deepcopy(parent_package)
    parent_convergence = p.pop('field_convergence'); p.pop('quality', None)
    p.pop('identity_normalization', None)
    before_facts = {layer: deepcopy(p['layers'][layer]) for layer in ('SITE','IMB')}
    before_cables = deepcopy(p['layers']['CABLE'])
    old_evidence = {(e['layer'],e['code'],e['field']):e for e in p['field_evidence']}
    p['layers']['PTECH'] = []; p['layers']['INFRASTRUCTURE'] = []
    p['relationships']['model_codes'] = [r for r in p['relationships']['model_codes'] if r['layer'] not in {'PTECH','INFRASTRUCTURE'}]
    to_output = Transformer.from_crs(metric_crs, p['crs'], always_xy=True).transform
    to_metric = Transformer.from_crs(p['crs'], metric_crs, always_xy=True).transform
    parent_infra={r['properties']['CODE']:r for r in parent_package['layers']['INFRASTRUCTURE']}
    source_geometries={r['model_id']:transform(to_metric,shape(parent_infra[r['code']]['geometry']))
        for r in parent_package['relationships']['model_codes'] if r['layer']=='INFRASTRUCTURE'}
    if len(source_geometries)!=len(parent_infra):raise ValueError('PTECH_PARENT_CARRIER_MODEL_BINDING')
    independent_physical=verify_physical_design(physical,source_geometries,selected_carriers=sorted(source_geometries),
        device_points=[transform(to_metric,shape(r['geometry'])) for layer in ('SITE','BOITE') for r in parent_package['layers'][layer]],
        building_points=[transform(to_metric,shape(r['geometry'])) for r in parent_package['layers']['IMB']],
        expected_policy=expected_policy if expected_policy is not None else DECLARED_G54_POLICY)
    schema = load_schema(); project = profile.get('project_values', {})
    sites = [r['properties'] for r in p['layers']['SITE']]
    def source_value(field, fallback=None):
        if project.get(field) is not None: return project[field]
        values = {r[field] for r in sites if r.get(field) is not None}
        return next(iter(values)) if len(values)==1 else fallback
    shared = dict(REF_PLAQUE=source_value('REF_PLAQUE'),STATUT='EN PROJET',
                  PROPRIETAIRE=source_value('PROPRIETAIRE'),GESTIONNAIRE=source_value('GESTIONNAIRE'))
    point_codes = {key:f'PTC-G54-{i:04d}' for i,key in enumerate(sorted(points),1)}
    link_codes = {r['link_id']:f'INF-G54-{i:04d}' for i,r in enumerate(sorted(links,key=lambda r:r['link_id']),1)}
    boxes = [(r['properties']['CODE'],transform(to_metric,shape(r['geometry']))) for r in p['layers']['BOITE']]
    mounts = defaultdict(list)
    for box, g in boxes:
        mounts[_unique_support(g,points)].append(box)
    def emit(layer, code, model_id, g, values):
        props = dict.fromkeys(schema[layer]); props.update({k:v for k,v in shared.items() if k in props});props.update(CODE=code,**values)
        output = transform(to_output,g)
        if 'X' in props: props.update(X=output.x,Y=output.y)
        p['layers'][layer].append(dict(geometry=mapping(output),properties=props))
        p['relationships']['model_codes'].append(dict(layer=layer,code=code,model_id=model_id,identity_basis='PROPOSED'))
        p.get('absence_reasons',{}).pop(layer,None)
    for key,value in sorted(points.items()):
        g = _geometry(value['geometry']); kind = value['type']
        if kind not in {'CHAMBRE','IMMEUBLE'} or g.geom_type!='Point':raise ValueError('PTECH_PROPOSED_POINT_TYPE')
        emit('PTECH',point_codes[key],key,g,dict(NOM=point_codes[key],TYPE=kind,NATURE='L2T' if kind=='CHAMBRE' else 'AUTRE',
            TYPE_APPUI='NA',NB_BOITIERS=len(mounts[key]),VILLE=source_value('VILLE',source_value('COMMUNE')),
            CODE_POSTAL=source_value('CODE_POSTAL'),COMMENT='PROPOSED;RESEARCH_L2T' if kind=='CHAMBRE' else 'PROPOSED;BUILDING_ENTRY'))
    for link in sorted(links,key=lambda r:r['link_id']):
        g = _geometry(link['geometry'])
        if g.geom_type!='LineString' or not g.is_valid or g.is_empty:raise ValueError('PTECH_PHYSICAL_LINK_GEOMETRY')
        if not link.get('source_carriers'):raise ValueError('PTECH_LINK_SOURCE_LINEAGE_REQUIRED')
        for endpoint,field in [(Point(g.coords[0]),'from_id'),(Point(g.coords[-1]),'to_id')]:
            if link[field] not in points or endpoint.distance(_geometry(points[link[field]]['geometry']))>TOLERANCE:
                raise ValueError('PTECH_INFRA_SUPPORT_ENDPOINT')
        if abs(link['length_m']-g.length)>TOLERANCE:raise ValueError('PTECH_LINK_LENGTH')
        emit('INFRASTRUCTURE',link_codes[link['link_id']],link['link_id'],g,dict(NOM=link_codes[link['link_id']],
            ORIGINE=point_codes[link['from_id']],EXTREMITE=point_codes[link['to_id']],TYPE='SOUTERRAIN',COMPOSITION='2WAY',
            LONGUEUR=g.length,COMMENT='PROPOSED;2WAY_RESEARCH;FILL_UNCONFIRMED'))
    p['relationships']['boite_support'] = []
    for key, box_codes in sorted(mounts.items()):
        for code in sorted(box_codes):
            p['relationships']['boite_support'].append(dict(boite_code=code,ptech_code=point_codes[key],basis='GENERATED_DESIGN',installation_confirmed=False))
            row=next(r for r in p['layers']['BOITE'] if r['properties']['CODE']==code)
            if 'CODE_PTC' in row['properties']: row['properties']['CODE_PTC']=point_codes[key]
    p['relationships']['cable_infrastructure'] = []; paths={}
    for cable in p['layers']['CABLE']:
        props=cable['properties']; code=props['CODE']
        keys=[] if cable['geometry'] is None else _carrier_path(transform(to_metric,shape(cable['geometry'])),links,points)
        paths[code]=[link_codes[k] for k in keys];props['CODE_INFRA']=paths[code][0] if len(keys)==1 else None
        for order,key in enumerate(keys):
            link=next(r for r in links if r['link_id']==key)
            p['relationships']['cable_infrastructure'].append(dict(cable_code=code,infrastructure_code=link_codes[key],order=order,
                physical_link_id=key,source_carriers=deepcopy(link['source_carriers']),installation_confirmed=False))
    p['association_expectations']['cable_paths']=paths
    # Every emitted link must be a complete segment of at least one optical path.
    if {r['infrastructure_code'] for r in p['relationships']['cable_infrastructure']}!=set(link_codes.values()):
        raise ValueError('PTECH_UNUSED_PHYSICAL_LINK')
    civil = unary_union([_geometry(r['geometry']) for r in links])
    if abs(civil.length-physical['civil_m'])>TOLERANCE or abs(sum(r['length_m'] for r in links)-civil.length)>TOLERANCE:
        raise ValueError('PTECH_CIVIL_QUANTITY')
    parent_civil=unary_union([transform(to_metric,shape(r['geometry'])) for r in parent_package['layers']['INFRASTRUCTURE']])
    if abs(parent_civil.length-civil.length)>TOLERANCE or not parent_civil.buffer(TOLERANCE).covers(civil) or not civil.buffer(TOLERANCE).covers(parent_civil):
        raise ValueError('PTECH_PARENT_CIVIL_CHANGED')
    p,zones=build_service_zones(p,boundary['geometry'],boundary_crs=boundary['crs'],boundary_basis=boundary['basis'],
                                source_refs=boundary['source_refs'],metric_crs=metric_crs)
    # Retain unchanged source/model evidence; new physical and relation fields
    # carry explicit proposal evidence before the normal field convergence pass.
    evidence=[]
    for layer,rows in p['layers'].items():
        for row in rows:
            for field,value in row['properties'].items():
                old=old_evidence.get((layer,row['properties']['CODE'],field))
                if old is not None and old['value']==value: evidence.append(deepcopy(old))
                else: evidence.append(dict(layer=layer,code=row['properties']['CODE'],field=field,value=value,
                    basis='MISSING' if value is None else 'GENERATED_DESIGN',rule_id='PROPOSED_PHYSICAL_ACCESS_AND_SERVICE_AREAS',
                    source_refs=['PHYSICAL_DESIGN:'+physical_digest],confidence=0.7 if value is not None else 0.,
                    scope='OBJECT',review_status='UNCONFIRMED_DESIGN'))
    p['field_evidence']=evidence
    p['physical_design']=dict(basis='GENERATED_DESIGN_DRAFT',policy=deepcopy(physical['policy']),cost=deepcopy(physical['cost']),
        counts=deepcopy(physical['counts']),civil_m=civil.length,metric_crs=str(metric_crs),
        numerical_consolidation=deepcopy(physical.get('numerical_consolidation',{})),
        link_lineage={link_codes[r['link_id']]:dict(model_id=r['link_id'],source_carriers=r['source_carriers']) for r in links},
        parent_field_convergence=parent_convergence,parent_package_digest=fingerprint(parent_package))
    p=enrich_design_fields(p,profile)
    p,identity=normalize_design_identities(p,source_profile=profile,source_codes=source_inventory)
    validate_field_convergence(p);validate_service_zones(p)
    # Identity normalization may change generated codes and references only.
    if p['layers']['SITE']!=before_facts['SITE']:raise ValueError('PTECH_SOURCE_SITE_CHANGED')
    for old,new in zip(before_facts['IMB'],p['layers']['IMB']):
        a,b=deepcopy(old),deepcopy(new)
        a['properties']['BPE_CODE']=identity['code_map'].get(a['properties']['BPE_CODE'],a['properties']['BPE_CODE'])
        if a!=b:raise ValueError('PTECH_SOURCE_IMB_CHANGED')
    if [r['geometry'] for r in p['layers']['CABLE']] != [r['geometry'] for r in before_cables]:raise ValueError('PTECH_OPTICAL_GEOMETRY_CHANGED')
    measured=sum(r['properties']['LONGUEUR'] or 0. for r in p['layers']['CABLE'])
    if abs(measured-sum(r['properties']['LONGUEUR'] or 0. for r in before_cables))>TOLERANCE:raise ValueError('PTECH_OPTICAL_QUANTITY_CHANGED')
    audit=dict(status='PASS',basis='GENERATED_DESIGN_DRAFT',code_map=identity['code_map'],identity=identity,zones=zones,
               physical_counts=physical['counts'],measured_cable_m=measured,measured_civil_m=civil.length,
               parent_source_facts_preserved=True,unknown_hardware_left_null=True,official_field_count=141,
               independent_physical_verification=independent_physical)
    return p,audit


def read_source_inventory(profile):
    """Read all eight original source layers, with every pinned component checked."""
    import geopandas as gpd
    pins=profile['source_pins']; inventory={}
    for path,digest in pins.items():
        if hashlib.sha256(Path(path).read_bytes()).hexdigest()!=digest:raise ValueError('PTECH_SOURCE_PIN_MISMATCH:'+path)
    schema=load_schema()
    for path in pins:
        layer=Path(path).stem.upper()
        if Path(path).suffix.lower()!='.shp' or layer not in schema:continue
        frame=gpd.read_file(path);inventory[layer]=[]
        for values in frame.drop(columns='geometry').to_dict('records'):
            values=normalise_properties(values,layer=layer)
            inventory[layer].append({key:value for key,value in values.items() if key in schema[layer]})
    if set(inventory)!=set(schema):raise ValueError('PTECH_FULL_SOURCE_INVENTORY_REQUIRED')
    return inventory


def remap_reservations(ledger,package,code_map):
    out=remap_design_references(ledger,code_map)
    cables={r['properties']['CODE']:r['properties'] for r in package['layers']['CABLE']}
    if len(out['cables'])!=len(cables) or {r['cable_code'] for r in out['cables']}!=set(cables):
        raise ValueError('PTECH_RESERVATION_BINDING')
    for row in out['cables']:
        p=cables[row['cable_code']]
        if (row['cable_capacity_cores']!=p['CAPACITE'] or row['planned_reserved_cores']+row['planned_unreserved_cores']!=p['CAPACITE']
            or row['actual_deployed_used_cores']!=0 or row['official_NB_FIBRE_UTIL']!=p['NB_FIBRE_UTIL']
            or row['official_NB_FIBRE_DISP']!=p['NB_FIBRE_DISP']):raise ValueError('PTECH_RESERVATION_BINDING')
    return out


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('case','run','output','source-records','physical','physical-policy','field-profile','boundary','site-registry'):
        parser.add_argument('--'+name,type=Path,required=True)
    parser.add_argument('--parent-proof',type=Path)
    parser.add_argument('--physical-proof',type=Path)
    args=parser.parse_args()
    from scripts.export_plan_joint import check_gate,assemble,verified_pins
    from cad2gis.design.independent_runs import read,dump,sha
    proof=args.parent_proof or args.case/'independent-verification.json'
    proof_doc,pins,checks=check_gate(args.case.resolve(),args.run.resolve(),proof.resolve(),args.site_registry.resolve(),args.field_profile.resolve())
    parent_path=args.source_records/'design-records.json' if args.source_records.is_dir() else args.source_records
    physical_proof_path=args.physical_proof or args.physical.parent/'physical-independent-verification.json'
    physical_proof=read(physical_proof_path)
    if physical_proof.get('status')!='PASS':raise ValueError('PTECH_EXTERNAL_PHYSICAL_PROOF_REQUIRED')
    physical_pins=verified_pins(physical_proof.get('pins'),physical_proof_path.parent)
    if args.physical.resolve() not in physical_pins or args.physical_policy.resolve() not in physical_pins:
        raise ValueError('PTECH_EXTERNAL_PHYSICAL_PROOF_BINDING')
    pins.update(physical_pins)
    if args.output.exists():raise ValueError('PTECH_OUTPUT_ALREADY_EXISTS')
    profile=read(args.field_profile);physical=read(args.physical);boundary=read(args.boundary)
    parent=read(parent_path)
    regenerated,_,_,_=assemble(args.case.resolve(),args.run.resolve(),read(args.site_registry),profile,fingerprint(proof_doc))
    if fingerprint(parent)!=fingerprint(regenerated):raise ValueError('PTECH_PARENT_RECORDS_CASE_BINDING')
    package,audit=complete_package(parent,physical,profile,boundary,read_source_inventory(profile),expected_policy=read(args.physical_policy)['parameters'])
    reservation_path=parent_path.parent/'planned-core-reservations.json'
    reservations=remap_reservations(read(reservation_path),package,audit['code_map'])
    pins.update({p.resolve():sha(p) for p in (parent_path,reservation_path,args.physical,args.physical_policy,args.field_profile,args.boundary,proof,physical_proof_path)})
    if any(sha(path)!=digest for path,digest in pins.items()):raise ValueError('PTECH_INPUT_CHANGED_DURING_EXPORT')
    args.output.mkdir(parents=True,exist_ok=False)
    dump(args.output/'design-records.json',package);dump(args.output/'physical-export-audit.json',audit)
    dump(args.output/'field-evidence.json',package['field_evidence']);dump(args.output/'schema.json',package['schema'])
    dump(args.output/'independent-verification.json',proof_doc)
    dump(args.output/'physical-independent-verification.json',physical_proof)
    dump(args.output/'planned-core-reservations.json',reservations)
    dump(args.output/'parent-proof-reference.json',dict(path=str(proof.resolve()),sha256=sha(proof),
        scope='FROZEN_PARENT_OPTICAL_PLAN_ONLY',recomputed_parent_checks=checks,
        physical_cost_scope='SEPARATE_DECLARED_RESEARCH_POLICY'))
    dump(args.output/'source-pins.json',{str(p):digest for p,digest in pins.items()})
    print(json.dumps(dict(status='PASS',counts=validate_package(package)['counts']),ensure_ascii=False),flush=True)


if __name__=='__main__':main()
