"""Project a saved design to a declared building-entry delivery boundary.

Indoor logical cables and floor equipment remain in the untouched parent.
No indoor length or indoor allowance is introduced by this transaction.
Entry BOITE capacity is a proposed incoming-fibre splice handoff capacity,
not a specification or certification of an indoor PBO product.
"""
from collections import Counter, defaultdict
from copy import deepcopy

from pyproj import Transformer
from shapely.geometry import shape
from shapely.ops import transform

from cad2gis.design.design_field_convergence import enrich_design_fields, validate_field_convergence
from cad2gis.design.design_service_zones import validate_service_zones
from cad2gis.design.boite_support_semantics import validate_boite_support_semantics
from cad2gis.design.eight_layer_output import validate_package
from cad2gis.scene.models import fingerprint
from scripts.export_plan_ptech import remap_reservations


def verify_imb_boundary_scope(parent, package, ledger):
    """Replay the saved scope against its parent, without calling projection."""
    old_cables={r['properties']['CODE']:r for r in parent['layers']['CABLE']}
    measured={k:r for k,r in old_cables.items() if r['geometry'] is not None}
    cables={r['properties']['CODE']:r for r in package['layers']['CABLE']}
    if cables!=measured:raise ValueError('IMB_BOUNDARY_EXTERNAL_CABLE_CHANGED')
    old_boxes={r['properties']['CODE']:r for r in parent['layers']['BOITE']}
    external_nodes={r['properties'][f] for r in measured.values() for f in ['ORIGINE','EXTREMITE']}
    boxes={r['properties']['CODE']:r for r in package['layers']['BOITE']}
    if set(boxes)!=(set(old_boxes)&external_nodes):raise ValueError('IMB_BOUNDARY_EQUIPMENT_SCOPE')
    relations=package['relationships']['premise_pbo'];by_building=defaultdict(list)
    for rel in relations:by_building[rel['premise_code']].append(rel)
    parents_by_building=defaultdict(set)
    for rel in parent['relationships']['premise_pbo']:parents_by_building[rel['premise_code']].add(rel['pbo_code'])
    reserved={row['cable_code']:row for row in ledger['cables']}
    project=Transformer.from_crs(package['crs'],package.get('physical_design',{}).get('metric_crs',package['crs']),always_xy=True).transform
    handoffs=[]
    for row in package['layers']['IMB']:
        props=row['properties'];code=props['CODE'];rows=by_building[code]
        if len(rows)!=1:raise ValueError('IMB_BOUNDARY_SINGLE_ENTRY_REQUIRED')
        rel=rows[0];entry=rel['pbo_code']
        if entry not in boxes or entry not in parents_by_building[code] or boxes[entry]['properties']['TYPE']!='PBO':
            raise ValueError('IMB_BOUNDARY_ENTRY_SOURCE_BINDING')
        box=boxes[entry];bp=box['properties'];units=props['NB_LOC_TOT'];incoming=cables.get(bp['CABLE_AMONT'])
        if incoming is None or incoming['properties']['EXTREMITE']!=entry:raise ValueError('IMB_BOUNDARY_INCOMING_REFERENCE')
        capacity=incoming['properties']['CAPACITE']
        if (type(capacity) is not int or capacity<units or bp['CAPACITE']!=capacity
                or bp['NB_LOGEMENT']!=units or rel['allocated_units']!=units):
            raise ValueError('IMB_BOUNDARY_HANDOFF_CAPACITY')
        if reserved.get(bp['CABLE_AMONT'],{}).get('planned_reserved_cores',-1)<units:
            raise ValueError('IMB_BOUNDARY_RESERVED_INCOMING_CAPACITY')
        if sum(rel['allocations'].values())!=units or props['BPE_CODE']!=entry:
            raise ValueError('IMB_BOUNDARY_DEMAND_BINDING')
        if transform(project,shape(row['geometry'])).distance(transform(project,shape(box['geometry'])))>1e-4:
            raise ValueError('IMB_BOUNDARY_ENTRY_GEOMETRY')
        a,b=deepcopy(box),deepcopy(old_boxes[entry])
        for item in (a,b):
            for field in ('CAPACITE','NB_LOGEMENT','COMMENT'):item['properties'].pop(field)
        if a!=b:raise ValueError('IMB_BOUNDARY_HANDOFF_SOURCE_CHANGED')
        handoffs.append(dict(imb_code=code,entry_boite_code=entry,units=units,incoming_capacity=capacity,
            proposed_handoff_splice_capacity=capacity,capacity_certified_product=False))
    for code,row in boxes.items():
        if row['properties']['TYPE']!='PBO' and row!=old_boxes[code]:raise ValueError('IMB_BOUNDARY_EXTERNAL_DEVICE_CHANGED')
    for layer in ('SITE','INFRASTRUCTURE','ZPM','ZNRO'):
        if package['layers'][layer]!=parent['layers'][layer]:raise ValueError('IMB_BOUNDARY_SOURCE_OR_ROUTE_CHANGED:'+layer)
    old_points=deepcopy(parent['layers']['PTECH']);new_points=deepcopy(package['layers']['PTECH'])
    mounts=Counter(row['properties']['CODE_PTC'] for row in boxes.values())
    for row in new_points:
        if row['properties']['NB_BOITIERS']!=mounts[row['properties']['CODE']]:raise ValueError('IMB_BOUNDARY_MOUNT_COUNT')
    for row in old_points+new_points:row['properties'].pop('NB_BOITIERS')
    if old_points!=new_points:raise ValueError('IMB_BOUNDARY_PHYSICAL_SUPPORT_CHANGED')
    old_imb={r['properties']['CODE']:deepcopy(r) for r in parent['layers']['IMB']}
    new_imb={r['properties']['CODE']:deepcopy(r) for r in package['layers']['IMB']}
    for collection in (old_imb,new_imb):
        for row in collection.values():
            for field in ('BPE_CODE','COMMENT'):row['properties'].pop(field)
    if old_imb!=new_imb:raise ValueError('IMB_BOUNDARY_IMB_FACTS_CHANGED')
    remap_reservations(ledger,package,{})
    validate_field_convergence(package);validate_service_zones(package);validate_boite_support_semantics(package)
    return dict(status='PASS',scope='EXTERNAL_NETWORK_THROUGH_IMB_ENTRY',handoffs=handoffs,
        all_buildings_single_entry=True,all_entry_capacities_cover_building_demand=True,
        measured_cable_records=len(cables),excluded_indoor_cables=len(old_cables)-len(cables),
        excluded_indoor_boxes=len(old_boxes)-len(boxes),building_count=len(handoffs),
        demand_units=sum(r['units'] for r in handoffs),indoor_length_estimated=False,
        indoor_allowance_included=False,external_geometry_topology_cores_preserved=True,
        handoff_box_research_unit_price_mad=290.,handoff_product_capacity_certified=False,
        parent_indoor_proof_applicable=False,external_parent_tree_and_load_proof_scope_only=True)


def project_imb_boundary(parent, profile, ledger):
    """Return ``(package, filtered_reservations, independent_scope_audit)``."""
    validate_field_convergence(parent)
    p=deepcopy(parent);p.pop('field_convergence');p.pop('quality',None)
    identity=p.pop('identity_normalization',None)
    measured={r['properties']['CODE']:r for r in p['layers']['CABLE'] if r['geometry'] is not None}
    nodes={r['properties'][field] for r in measured.values() for field in ['ORIGINE','EXTREMITE']}
    p['layers']['CABLE']=[r for r in p['layers']['CABLE'] if r['properties']['CODE'] in measured]
    p['layers']['BOITE']=[r for r in p['layers']['BOITE'] if r['properties']['CODE'] in nodes]
    boxes={r['properties']['CODE']:r for r in p['layers']['BOITE']}
    prior=defaultdict(list)
    for rel in parent['relationships']['premise_pbo']:prior[rel['premise_code']].append(rel)
    relations=[];entry_seen=set()
    for row in p['layers']['IMB']:
        props=row['properties'];code=props['CODE'];entries={r['pbo_code'] for r in prior[code] if r['pbo_code'] in boxes}
        if len(entries)!=1:raise ValueError('IMB_BOUNDARY_SINGLE_ENTRY_REQUIRED')
        entry=entries.pop()
        if entry in entry_seen:raise ValueError('IMB_BOUNDARY_SHARED_ENTRY_REQUIRES_REVIEW')
        entry_seen.add(entry);box=boxes[entry]['properties'];units=props['NB_LOC_TOT'];incoming=measured.get(box['CABLE_AMONT'])
        if incoming is None or incoming['properties']['CAPACITE']<units:raise ValueError('IMB_BOUNDARY_HANDOFF_CAPACITY')
        box.update(CAPACITE=incoming['properties']['CAPACITE'],NB_LOGEMENT=units,
            COMMENT='PROPOSED_IMB_HANDOFF;FIBRE_CAP;PRODUCT_UNCERTIFIED')
        props.update(BPE_CODE=entry,COMMENT='BOUNDARY_AT_IMB_ENTRY;INDOOR_OUT_OF_SCOPE')
        allocations=Counter()
        for rel in prior[code]:allocations.update(rel['allocations'])
        relations.append(dict(premise_code=code,pbo_code=entry,allocated_units=units,allocations=dict(allocations),
            capacity_basis='PROPOSED_INCOMING_FIBRE_HANDOFF_SPLICE_CAPACITY_NOT_INDOOR_PBO_PRODUCT',
            service_capacity=box['CAPACITE'],mounting_confirmed=False,indoor_scope=False))
    p['relationships']['premise_pbo']=relations;p['association_expectations']['premise_pbo']=deepcopy(relations)
    p['association_expectations']['cable_paths']={k:v for k,v in p['association_expectations']['cable_paths'].items() if k in measured}
    for name in ('cable_infrastructure','cable_installation_segments'):
        if name in p['relationships']:p['relationships'][name]=[r for r in p['relationships'][name] if r['cable_code'] in measured]
    p['relationships']['boite_support']=[r for r in p['relationships']['boite_support'] if r['boite_code'] in boxes]
    p['relationships']['model_codes']=[r for r in p['relationships']['model_codes']
        if (r['layer']!='CABLE' or r['code'] in measured) and (r['layer']!='BOITE' or r['code'] in boxes)]
    mounts=Counter(r['properties']['CODE_PTC'] for r in boxes.values())
    for row in p['layers']['PTECH']:row['properties']['NB_BOITIERS']=mounts[row['properties']['CODE']]
    old_evidence={(e['layer'],e['code'],e['field']):e for e in parent['field_evidence']};evidence=[]
    digest=fingerprint(parent)
    for layer,rows in p['layers'].items():
        for row in rows:
            for field,value in row['properties'].items():
                old=old_evidence.get((layer,row['properties']['CODE'],field))
                if old is not None and old['value']==value:evidence.append(deepcopy(old))
                else:evidence.append(dict(layer=layer,code=row['properties']['CODE'],field=field,value=value,
                    basis='MISSING' if value is None else 'GENERATED_DESIGN',rule_id='EXPLICIT_IMB_BOUNDARY_HANDOFF_SCOPE',
                    source_refs=['PARENT_PACKAGE:'+digest,'USER_SCOPE:STOP_AT_IMB_ENTRY'],confidence=.7 if value is not None else 0.,scope='OBJECT',review_status='UNCONFIRMED_DESIGN'))
    p['field_evidence']=evidence
    p['scope_projection']=dict(scope='EXTERNAL_NETWORK_THROUGH_IMB_ENTRY',parent_package_digest=digest,
        archived_indoor_cable_codes=[r['properties']['CODE'] for r in parent['layers']['CABLE'] if r['geometry'] is None],
        archived_indoor_box_codes=[r['properties']['CODE'] for r in parent['layers']['BOITE'] if r['properties']['CODE'] not in boxes],
        original_identity_audit_digest=fingerprint(identity) if identity else None,
        indoor_length_estimated=False,indoor_allowance_included=False,parent_indoor_proof_applicable=False)
    p=enrich_design_fields(p,profile)
    filtered=deepcopy(ledger);filtered['cables']=[r for r in filtered['cables'] if r['cable_code'] in measured]
    audit=verify_imb_boundary_scope(parent,p,filtered)
    validate_package(p)
    return p,filtered,audit
