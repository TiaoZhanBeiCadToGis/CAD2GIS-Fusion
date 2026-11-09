"""Revalidate actual proposed geometry before a well transaction is accepted."""
from copy import deepcopy
from pyproj import Transformer
from shapely.geometry import shape
from shapely.ops import transform,unary_union

NUMERIC_EPSILON_M=.001
BOUNDARY_ROUNDTRIP_IDENTITY_M=1e-7


def _index(package,layer):return {r['properties']['CODE']:r for r in package['layers'].get(layer,[])}


def build_candidate_validator(baseline,record,*,public_allowed,road_validator,private_lines=(),group_contracts=(),frozen_pm_leads=None):
    from manual_graph_constraints import require_manual_package
    from generic_group_constraints import audit as group_audit
    before=deepcopy(baseline);metric=record['crs']
    to_metric=Transformer.from_crs(before['crs'],metric,always_xy=True).transform
    private=[shape(g)if isinstance(g,dict)else g for g in private_lines]
    protected={};transport=[];protected_supports=set()
    for layer,mode in [('CABLE','MODE_POSE'),('INFRASTRUCTURE','TYPE')]:
        for code,row in _index(before,layer).items():
            props=row['properties'];fixed=props.get(mode)!='SOUTERRAIN' or layer=='CABLE'and props.get('TYPE_CABLE')=='TRANSPORT'
            if fixed:
                protected[layer,code]=deepcopy(row)
                if props.get(mode)!='SOUTERRAIN':private.append(transform(to_metric,shape(row['geometry'])))
                if layer=='INFRASTRUCTURE':protected_supports.update([props.get('ORIGINE'),props.get('EXTREMITE')])
            if layer=='CABLE'and props.get('TYPE_CABLE')=='TRANSPORT':transport.append(transform(to_metric,shape(row['geometry'])))
    for row in before['layers'].get('BOITE',[]):
        if row['properties'].get('TYPE')=='PBO':protected_supports.add(row['properties'].get('CODE_PTC'))
    # Only exact pre-existing private corridors are admitted here. The mask is
    # never a general building buffer or a new physical permission.
    allowed=public_allowed.union(unary_union(private)).union(unary_union(transport))
    # Both geometries are immutable snapshots for this validator. Prepare the
    # exact same numeric masks once; all candidate/manual/road checks stay fresh.
    allowed_buffer=allowed.buffer(NUMERIC_EPSILON_M)
    buildings={r['properties']['CODE']:shape(r['geometry'])for r in record.get('layers',{}).get('buildings',[])}
    building_interiors={owner:polygon.buffer(-BOUNDARY_ROUNDTRIP_IDENTITY_M,join_style=2)for owner,polygon in buildings.items()}
    entries=before.get('full_service_contract',{}).get('entry_references',{})
    pm_leads={code:unary_union([shape(g)if isinstance(g,dict)else g for g in rows])for code,rows in(frozen_pm_leads or {}).items()}

    def validate(candidate):
        if candidate['crs']!=before['crs']:raise ValueError('WELL_CANDIDATE_SOURCE_CRS_CHANGED')
        for layer in ['SITE','IMB']:
            if _index(candidate,layer)!=_index(before,layer):raise ValueError('WELL_FIXED_ASSET_CHANGED:'+layer)
        original_pbos={k:v for k,v in _index(before,'BOITE').items()if v['properties'].get('TYPE')=='PBO'}
        new_pbos={k:v for k,v in _index(candidate,'BOITE').items()if v['properties'].get('TYPE')=='PBO'}
        if new_pbos!=original_pbos:raise ValueError('WELL_FIXED_PBO_CHANGED')
        if candidate.get('relationships',{}).get('premise_pbo')!=before.get('relationships',{}).get('premise_pbo'):
            raise ValueError('WELL_SERVICE_ASSIGNMENT_CHANGED')
        if candidate.get('full_service_contract',{}).get('entry_references')!=entries:raise ValueError('WELL_BUILDING_ENTRY_CHANGED')
        for (layer,code),row in protected.items():
            actual=_index(candidate,layer).get(code)
            if actual is None or actual['geometry']!=row['geometry'] or any(actual['properties'].get(k)!=v for k,v in row['properties'].items()if v is not None):
                raise ValueError('WELL_PROTECTED_ROUTE_CHANGED:'+layer+':'+code)
        points=_index(candidate,'PTECH');old_points=_index(before,'PTECH')
        for code in protected_supports:
            if code in old_points and (code not in points or points[code]['geometry']!=old_points[code]['geometry']):
                raise ValueError('WELL_PROTECTED_SUPPORT_CHANGED:'+str(code))
        lines=[]
        for row in candidate['layers'].get('INFRASTRUCTURE',[]):
            props=row['properties']
            if props.get('TYPE')!='SOUTERRAIN':continue
            line=transform(to_metric,shape(row['geometry']));lines.append(line)
            if not allowed_buffer.covers(line):raise ValueError('WELL_OUTSIDE_ADMITTED_GROUND:'+props['CODE'])
            # Observed transport remains a source fact, not a permission to
            # generate a new road crossing alongside it.
            observed=unary_union(transport)
            if not (not observed.is_empty and observed.buffer(NUMERIC_EPSILON_M).covers(line))and not road_validator(line):
                raise ValueError('WELL_ROAD_CROSSING_CONSTRAINT:'+props['CODE'])
        for row in candidate['layers'].get('CABLE',[]):
            props=row['properties']
            if props.get('MODE_POSE')!='SOUTERRAIN' or props.get('TYPE_CABLE')=='TRANSPORT':continue
            line=transform(to_metric,shape(row['geometry']))
            for owner,polygon in buildings.items():
                # WGS84 <-> project-metre replay can put a long facade run a
                # few nanometres inside its own exact boundary. Ignore only
                # that coordinate identity noise, not a 0.45mm new shortcut.
                interior=line.intersection(building_interiors[owner])
                # A fixed PM can have a previously admitted exit through its
                # host building. Preserve that exact lead, never an enlarged
                # building tolerance or an alternative shortcut through it.
                lead=pm_leads.get(props.get('ORIGINE'))
                if lead is not None:interior=interior.difference(lead.buffer(NUMERIC_EPSILON_M))
                if interior.length>NUMERIC_EPSILON_M and props.get('EXTREMITE')!=entries.get(owner):
                    raise ValueError('WELL_PUBLIC_BUILDING_TRANSIT:'+props['CODE']+':'+owner)
        groups=group_audit(lines,group_contracts)
        if groups['status']!='PASS':raise ValueError('WELL_GROUP_ENTRY_LIMIT:'+str(groups))
        manual=require_manual_package(candidate,record,selected_edges=[dict(geometry=g.__geo_interface__,private_building=True)for g in private])
        return dict(status='PASS',metric_crs=metric,source_private_and_transport_preserved=True,source_fixed_assets_preserved=True,
            ground_boundary_tolerance_m=0,building_boundary_tolerance_m=0,checked_underground_segments=len(lines),
            boundary_roundtrip_identity_m=BOUNDARY_ROUNDTRIP_IDENTITY_M,
            group_entries=groups,manual_graph_constraints=manual)
    return validate


def review_candidate_wells(package,mode,raw,profile,*,record,public_allowed,road_validator,
                           private_lines=(),group_contracts=(),frozen_pm_leads=None,seconds=30.,maxpairs=30):
    from cad2gis.design.goal_well_review import review_goal_wells
    validate=build_candidate_validator(package,record,public_allowed=public_allowed,road_validator=road_validator,
        private_lines=private_lines,group_contracts=group_contracts,frozen_pm_leads=frozen_pm_leads)
    validate(package)
    proposed,audit=review_goal_wells(package,mode,raw,profile,seconds=seconds,maxpairs=maxpairs,candidate_validator=validate)
    audit['accepted_geometry_constraints']=validate(proposed)
    audit['integration_stage']='BEFORE_FIXED_INDOOR_CONFIGURATION_AND_FINAL_SELECTION'
    proposed['goal_well_review']=deepcopy(audit)
    return proposed,audit
