"""Independent public/private audit against the selected frozen building union."""
import argparse,json,hashlib
from pathlib import Path
from shapely.geometry import shape,Point
from shapely.ops import unary_union

def read(path):return json.loads(path.read_text('utf8'))

def audit(job,mode):
    surface=read(job/'prepared/design-surfaces.json');faces={f['properties']['CODE']:shape(f['geometry']) for f in surface['layers']['buildings']}
    static=[shape(f['geometry']) for f in surface['layers'].get('obstacles_static',[])]
    all_buildings=unary_union([*faces.values(),*static]);interior=all_buildings.buffer(-.001)
    selection=read(job/'solve/delivery'/mode/'selection.json')['winner'];network=read(Path(selection['directory'])/'network.json')
    frozen=read(job/'solve/graph/public-graph.json')
    root_leads=[shape(e['geometry']) for e in frozen['edges'] if 'root' in [e['from_node'],e['to_node']]]
    failures=[];counts=dict(public=0,private_entry=0,fixed_pm_access=0);public_inside=0.;private_foreign=0.
    for district in network['districts']:
        root=district['root'];root_point=shape(district['points'][root]);pm_owned=[g for g in faces.values() if g.covers(root_point)]
        for row in district['edges']:
            line=shape(row['geometry']);owner=row.get('private_building');ends=[row['from_node'],row['to_node']]
            if owner:
                counts['private_entry']+=1
                if owner not in faces or 'entry:'+owner not in ends:failures.append(dict(reason='PRIVATE_OWNER_OR_TERMINAL',edge=ends));continue
                foreign=unary_union([g for c,g in faces.items() if c!=owner]+static).buffer(-.001)
                amount=line.intersection(foreign).length;private_foreign+=amount
                if amount>.001:failures.append(dict(reason='PRIVATE_ENTRY_CROSSES_FOREIGN_BUILDING',owner=owner,inside_m=amount,edge=ends))
            elif root in ends:
                counts['fixed_pm_access']+=1
                forbidden=all_buildings.difference(unary_union(pm_owned)).buffer(-.001)
                amount=line.intersection(forbidden).length
                # Replay serializes metric geometry without the earlier source
                # tags. Check the actual frozen lead, not a missing label.
                matching=any(lead.buffer(.001).covers(line) and line.length<=lead.length+.001 for lead in root_leads)
                if not matching or amount>.001:failures.append(dict(reason='PM_ACCESS_NOT_FROZEN_LEAD_OR_FOREIGN_CROSSING',inside_m=amount,edge=ends))
            else:
                counts['public']+=1;amount=line.intersection(interior).length;public_inside+=amount
                if amount>.001:failures.append(dict(reason='PUBLIC_TRUNK_INSIDE_BUILDING_UNION',inside_m=amount,edge=ends,geometry=row['geometry']))
    return dict(status='PASS' if not failures else 'FAIL',mode=mode,edge_counts=counts,
        public_trunk_inside_building_m=public_inside,private_entry_inside_foreign_building_m=private_foreign,
        shared_walls_tested_against_building_union=True,numerical_tolerance_m=.001,
        building_engineering_tolerance_m=0,failures=failures,
        prepared_surface_sha256=hashlib.sha256((job/'prepared/design-surfaces.json').read_bytes()).hexdigest(),
        fixed_pm_own_building_access_separately_checked=True,
        pm_lead_verified_against_frozen_candidate_geometry=True)

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('job');args=parser.parse_args();job=Path(args.job)
    result={mode:audit(job,mode) for mode in ['COST','LENGTH']}
    (job/'public-building-avoidance-audit.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),'utf8')
    print(json.dumps(result,ensure_ascii=False,indent=2))
    raise SystemExit(0 if all(r['status']=='PASS' for r in result.values()) else 1)
