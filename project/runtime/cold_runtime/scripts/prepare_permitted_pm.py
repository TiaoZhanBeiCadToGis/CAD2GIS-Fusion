"""Attach only user-confirmed source SITE locations to a source-derived graph."""
from pathlib import Path
from copy import deepcopy
import sys,argparse,json
WORK=Path(__file__).resolve().parents[1];sys.path.insert(0,str(WORK));sys.dont_write_bytecode=True
from cad2gis.design.independent_runs import read,dump,sha


def prepare(source,site_input,permission,output):
    from scripts.verify_auto_pm import frozen
    from cad2gis.scene.models import fingerprint
    from cad2gis.design.independent_io import GenerationIOGuard
    f=frozen(source);policy=read(permission);ids=set(policy['eligible_pm_ids']);facts=[r for r in read(site_input)['known_sites'] if r['id'] in ids];assert {r['id'] for r in facts}==ids
    output.mkdir(exist_ok=False)
    for n in ['catalog.json','policy.json','source-input.json','source-rules.json','source-prices.json']:(output/n).write_bytes((source/n).read_bytes())
    dump(output/'site-facts.json',facts);(output/'site-permission-policy.json').write_bytes(permission.read_bytes())
    with GenerationIOGuard(inputs=list(output.glob('*.json')),output=output,code_root=WORK) as guard:
        from shapely.geometry import shape
        from shapely.ops import transform,unary_union
        from pyproj import Transformer
        from cad2gis.design.site_permissions import require_permitted_site
        from cad2gis.design.pm_hierarchy import attach_site,rehash
        from cad2gis.design.construction_alignment import catalog_from_record
        from cad2gis.design.full_graph_routing import FullGraphPaths
        value=read(output/'source-input.json');facts=read(output/'site-facts.json');c=catalog_from_record(read(output/'catalog.json'));c.problem.pop('rooted_backbone',None)
        value['known_sites']+=facts;value.pop('input_digest');value['input_digest']=fingerprint(value);dump(output/'source-input.json',value)
        tf=Transformer.from_crs(value['crs'],c.metric_crs,always_xy=True);surface=c.access_evidence['__surface__'];roofs=unary_union([shape(g) for g in surface['hard_roofs']]);sites=[];anchors=[]
        for site in facts:
            p=transform(tf.transform,shape(site['geometry']));row=dict(**site,survey_confirmed=True,permission_confirmed=True,installation_allowed=True,evidence_ref='USER_CONFIRMATION_20261031_SURVEY_AND_INSTALLATION_PERMISSION',node='site:'+site['id'])
            audit=require_permitted_site(row,p,roofs);row.update(outside_building_masks=True,distance_to_building_mask_m=roofs.distance(p));anchor=attach_site(c,row['node'],p);assert anchor['node']==row['node'];sites.append(row);anchors.append(anchor)
        registry=dict(status='USER_CONFIRMED_PERMITTED_SITE_INVENTORY',sites=sites,geometry_crs=value['crs'],all_location_subsets_enumerated=True,permission_document_independently_reviewed=False)
        nodes=[r['node'] for r in sites];old=c.problem['branches'];c.problem['branches']=sorted(set(old)|set(nodes));paths=FullGraphPaths(c);c.problem['branches']=old
        def route(a,b):
            _,pred=paths.paths(a);walk=[b]
            while walk[-1]!=a:walk.append(pred[walk[-1]][0])
            walk.reverse();keys=[]
            for x,t,y in zip(walk[::2],walk[1::2],walk[2::2]):
                first,last,parts=paths.segments[t];keys.extend(parts if first==x else reversed(parts))
            return keys
        distances={i:{j:paths.distance(j,r['node']) for j in nodes} for i,r in c.demand_index.items() if r['units']};routes={i+'|'+j:route(j,c.demand_index[i]['node']) for i in distances for j in nodes};root=c.problem['root'];q=dict(nodes=nodes,distances=distances,routes=routes,root_routes={n:route(root,n) for n in nodes},root_distances={n:paths.distance(root,n) for n in nodes},site_eligibility='USER_CONFIRMED_SURVEY_AND_PERMISSION',automatic_unconfirmed_locations_allowed=False)
        scenarios=[dict(id='only-A',nodes=[nodes[0]],k=1),dict(id='only-B',nodes=[nodes[1]],k=1),dict(id='both',nodes=nodes,k=2)];rehash(c)
        for n,obj in [('catalog.json',c.to_record()),('candidate-paths.json',q),('site-registry.json',registry),('anchors.json',anchors),('scenarios.json',scenarios),('read-audit.json',guard.report())]:dump(output/n,obj)
        assert not guard.denied
        freeze=dict(status='PERMISSION_CONSTRAINED_PM_CANDIDATES_FROZEN',parent_preparation_digest=f['digest'],site_coordinates_are_fixed_source_inputs=True,manual_optical_routes_read=False,pins={p.name:sha(p) for p in output.glob('*.json') if p.name!='freeze.json'});freeze['digest']=fingerprint(freeze);dump(output/'freeze.json',freeze);print('PERMITTED_PM_PREPARATION_PASS',nodes,flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser()
    for n in ['source','site-input','permission','output']:p.add_argument('--'+n,type=Path,required=True)
    a=p.parse_args();prepare(a.source,a.site_input,a.permission,a.output)
