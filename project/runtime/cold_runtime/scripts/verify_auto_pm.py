"""Recompute selected network quantities, capacities and optical study budgets."""
from pathlib import Path
from collections import Counter
import sys,math,argparse
WORK=Path(__file__).resolve().parents[1];sys.path.insert(0,str(WORK))
from cad2gis.design.independent_runs import read,dump,sha
from cad2gis.scene.models import fingerprint


def frozen(path):
    f=read(path/'freeze.json');c=dict(f);d=c.pop('digest');assert fingerprint(c)==d,('FREEZE_DIGEST',path)
    for n,h in f['pins'].items():assert sha(path/n)==h,('PIN',path,n)
    return f


def verify_transport(p,transport,sites,policy,prices):
    import networkx as nx
    root=p['root'];pmloads={s['node']:s['load'] for s in sites};junctions=set(transport['junctions']);segments=transport['segments'];g=nx.DiGraph();g.add_node(root);cs={r['carrier_id']:r for r in p['carriers']};physical=nx.Graph();seenkeys=set()
    assert not junctions&({root}|set(pmloads)),'TRANSPORT_JUNCTION_IDENTITY'
    for s in segments:
        a,b=s['from_node'],s['to_node'];assert not g.has_edge(a,b),'TRANSPORT_DUPLICATE_SEGMENT';g.add_edge(a,b)
        current=a;distance=0.
        for key in s['carriers']:
            assert key not in seenkeys,'TRANSPORT_PHYSICAL_EDGE_REUSED';seenkeys.add(key);r=cs[key]
            assert current in {r['from_node'],r['to_node']},'TRANSPORT_PATH_BINDING'
            current=r['to_node'] if current==r['from_node'] else r['from_node'];distance+=r['length_m'];physical.add_edge(r['from_node'],r['to_node'])
        assert current==b and math.isclose(distance,s['length_m'],abs_tol=1e-6),'TRANSPORT_PATH_BINDING'
    assert set(g)=={root,*pmloads,*junctions} and nx.is_arborescence(g) and g.in_degree(root)==0,'TRANSPORT_ROOTED_TOPOLOGY'
    assert nx.is_tree(physical),'TRANSPORT_PHYSICAL_TREE'
    assert seenkeys=={r['key'] for r in transport['physical_tree_edges']},'TRANSPORT_PHYSICAL_TREE_BINDING'
    local={n:math.ceil(load*policy['direct_fraction'])+math.ceil((load-math.ceil(load*policy['direct_fraction']))/policy['splitter_ratio']) for n,load in pmloads.items()};subtree={n:local.get(n,0) for n in g}
    for n in reversed(list(nx.topological_sort(g))):subtree[n]+=sum(subtree[child] for child in g.successors(n))
    assert transport['core_demand']==local and transport['shared_trunk_cores']==subtree[root],'TRANSPORT_CORE_CONSERVATION'
    for s in segments:
        assert s['cores']==subtree[s['to_node']],'TRANSPORT_CORE_CONSERVATION'
        assert next(t['capacity'] for t in prices['cable_specs'] if t['spec_id']==s['spec_id'])>=subtree[s['to_node']],'TRANSPORT_CABLE_CAPACITY'
    for n in junctions:assert 0<subtree[n]<=144 and 1<=g.out_degree(n)<=6 and g.in_degree(n)==1 and g.degree(n)<=7,'TRANSPORT_BPE_CAPACITY_PORTS'
    assert g.out_degree(root)<=8,'TRANSPORT_NRO_PORTS'
    return dict(status='PASS',pm_upstream_cores=local,shared_trunk_cores=subtree[root],junction_core_and_port_conservation=True,logical_and_physical_tree=True)


def verify_site_selection(sites,registry):
    from cad2gis.design.site_permissions import require_site_layer_permissions
    return require_site_layer_permissions([dict(properties=dict(TYPE='PM',CODE=s['site']['code']),geometry=s['site']['geometry']) for s in sites],registry)


def verify_case(case,policy,source_input,prices,source_catalog,site_registry=None):
    from cad2gis.design.echo.facility_optical import check_facility
    from cad2gis.design.echo.indoor_models import IndoorBuildingPlan,IndoorRules
    from cad2gis.design.echo.indoor_verify import verify_indoor
    from shapely.geometry import shape
    from shapely.ops import unary_union
    from scripts.evaluate_independent_design import cable_geometry
    summary=read(case/'summary.json');transport=read(case/'transport.json');sites=read(case/'sites.json');choice=read(case/'assignment.json');base=read(case/'static-catalog.json')
    points={n:shape(g) for n,g in base['points'].items()};geoms={n:shape(g) for n,g in base['geometries'].items()};types={t['id']:t for t in policy['types']};allunits={r['id']:r['units'] for r in source_input['premises'] if r['units']}
    assert base['geometries']==source_catalog['geometries'] and base['points']==source_catalog['points'],'SOURCE_GEOMETRY_BINDING'
    assert set(choice['assignment'])==set(allunits) and len(sites)==summary['k']==len(choice['sites'])
    assert len({s['node'] for s in sites})==len(sites)
    if site_registry:verify_site_selection(sites,site_registry)
    transport_check=verify_transport(base['problem'],transport,sites,policy,prices)
    keys=set();lengths=Counter();records=[];ownedall=set();optical=[];nro=base['problem']['root'];parenttransport={s['to_node']:s for s in transport['segments']}
    assert sum(s['from_node']==nro for s in transport['segments'])<=8
    def transport_distance(node):
        distance=0.;seen=set()
        while node!=nro:
            assert node not in seen;seen.add(node);s=parenttransport[node];distance+=s['length_m'];node=s['from_node']
        return distance
    for j,site in enumerate(sites,1):
        d=case/('pm-'+str(j));c=read(d/'catalog.json');r=read(d/'result.json');v=read(d/'input.json');rules=read(d/'rules.json');p=c['problem'];s=r['solution'];check=check_facility(p,s)
        assert check['status']=='PASS' and check==r['check'],'CANONICAL_ORACLE_BINDING'
        assert c['catalog_digest']==r['catalog_digest']
        cc=dict(c);cd=cc.pop('catalog_digest');assert fingerprint(cc)==cd,'CATALOG_DIGEST'
        assert c['geometries']==base['geometries'] and c['points']==base['points']
        owned={i for i,n in choice['assignment'].items() if n==site['node']};assert owned=={r['id'] for r in v['premises']} and not ownedall&owned;ownedall|=owned
        assert v['total_units']==site['load']==sum(allunits[i] for i in owned)==choice['loads'][site['node']]
        assert site['type']==choice['sites'][site['node']]
        t=types[site['type']];assert site['load']<=t['capacity'] and t['nominal_distribution_ports']>=math.ceil(site['load']/0.8)
        direct=math.ceil(policy['direct_fraction']*site['load']);split=math.ceil((site['load']-direct)/policy['splitter_ratio']);assert split<=t['splitter_slots'] and t['physical_splitter_trays']>=math.ceil(split*1.25)
        assert v['known_sites']==[site['site']]
        if site_registry:
            from cad2gis.design.site_permissions import require_site_layer_permissions,require_permitted_site
            approved=next(s for s in site_registry['sites'] if s['id']==site['site']['id'])
            assert approved['node']==site['node'] and site['site']['authority']=='SOURCE_OBSERVATION'
            roof=unary_union([shape(g) for g in base['access_evidence']['__surface__']['hard_roofs']]);require_permitted_site(approved,points[site['node']],roof)
        else:assert site['site']['authority']=='RESEARCH_ASSUMED_KNOWN_SITE'
        ir=IndoorRules.model_validate(rules['indoor'])
        for plan in c['indoor_plans'].values():assert not verify_indoor(IndoorBuildingPlan.model_validate(plan),ir),'INDOOR_ORACLE'
        aa={a['arc_id']:a for a in p['arcs']};parent={aa[k]['to_node']:(aa[k]['from_node'],aa[k]) for k in s['cables']}
        ins=sum(a['to_node']==site['node'] for a in transport['segments']);outs=sum(a['from_node']==site['node'] for a in transport['segments']);distribution=sum(aa[a]['from_node']==site['node'] for a in s['cables'])
        assert ins==1 and distribution<=policy['distribution_outlets'] and ins+outs+distribution<=policy['max_total_attachments'],'PM_GLOBAL_PORTS'
        for a,sp in s['cables'].items():
            arc=aa[a]
            if arc.get('kind')=='INDOOR_PASS_THROUGH':continue
            line=cable_geometry(p,points,geoms,arc);assert math.isclose(line.length,arc['length_m'],abs_tol=1e-5);lengths[sp]+=line.length
        opticaldist=[]
        for box in s['pbos']:
            cur=box;distance=transport_distance(site['node']);seen=set()
            while cur!=site['node']:
                assert cur not in seen;seen.add(cur);cur,arc=parent[cur];distance+=arc['length_m']
            o=policy['optical_budget'];loss=10*math.log10(policy['splitter_ratio'])+o['splitter_excess_db']+o['connector_splice_allowance_db']+o['reserve_db']+o['fiber_db_per_km']*distance/1000
            assert loss<=o['max_loss_db'],'OPTICAL_STUDY_BUDGET';opticaldist.append((distance,loss))
        optical.append(dict(pm=j,max_known_nro_to_pbo_m=max(x[0] for x in opticaldist),max_study_loss_db=max(x[1] for x in opticaldist),unknown_indoor_length_included=False,manufacturer_optical_certification=False))
        b=check['budget'];keys.update(b['selected_carriers']);records.append(dict(pm=j,node=site['node'],units=v['total_units'],buildings=len(owned),cable_m=b['cable_m'],civil_m=b['civil_m'],pbo=len(s['pbos']),bpe=len(s['devices']),distribution_outlets=distribution,total_attachments=ins+outs+distribution))
    assert ownedall==set(allunits) and sum(allunits.values())==1018 and len(allunits)==51
    for s in transport['segments']:
        line=cable_geometry(base['problem'],points,geoms,s);assert math.isclose(line.length,s['length_m'],abs_tol=1e-5);lengths[s['spec_id']]+=line.length;keys.update(s['carriers'])
        assert next(x['capacity'] for x in prices['cable_specs'] if x['spec_id']==s['spec_id'])>=s['cores']
    civil=unary_union([geoms[k] for k in sorted(keys)]).length;cable=sum(lengths.values());cost=dict(civil=400*civil,cable=sum(next(s['cost'] for s in prices['cable_specs'] if s['spec_id']==sp)*n for sp,n in lengths.items()),boxes=290*sum(r['pbo'] for r in records)+650*(sum(r['bpe'] for r in records)+len(transport['junctions'])),pm=sum(types[s['type']]['opening_cost'] for s in sites))
    assert records==summary['pm'] and sorted(keys)==summary['selected_carriers']
    assert math.isclose(civil,summary['civil_m'],abs_tol=1e-4) and math.isclose(cable,summary['cable_m'],abs_tol=1e-4),('GEOMETRY_QUANTITY_RESIDUAL',civil-summary['civil_m'],cable-summary['cable_m'])
    assert set(lengths)==set(summary['cable_m_by_spec']) and all(math.isclose(n,summary['cable_m_by_spec'][sp],abs_tol=1e-4) for sp,n in lengths.items())
    assert all(math.isclose(cost[k],summary['cost_components'][k],abs_tol=.01) for k in cost)
    assert math.isclose(1.1*sum(cost.values()),summary['estimate_mad_ht'],abs_tol=.01)
    axes=base['access_evidence']['__surface__']['reviewed_corridor_axes'];assert len(axes)==35 and all(a['root_connected'] and a['axis_free_ground'] for a in axes.values())
    return dict(status='PASS',mode=summary['mode'],k=summary['k'],civil_m=civil,cable_m=cable,estimate_mad_ht=summary['estimate_mad_ht'],metric_residuals_m=dict(civil=civil-summary['civil_m'],cable=cable-summary['cable_m']),quantity_tolerance_m=.0001,optical_study=optical,transport_conservation=transport_check,covered_buildings=51,covered_units=1018,reviewed_source_corridors=35,global_pm_ports='PASS',actual_duct_fill_verified=False)


def verify(root,runs,output):
    first=frozen(root/'source-graph-01');rebuild=frozen(root/'independent-source-rebuild-01');assert read(root/'source-graph-01/catalog.json')==read(root/'independent-source-rebuild-01/catalog.json')
    assert not read(root/'source-graph-01/read-audit.json')['denied'] and not read(root/'independent-source-rebuild-01/read-audit.json')['denied']
    prepared=frozen(root/'prepared-07');v=read(root/'prepared-07/source-input.json');assert len(v['known_sites'])==1
    replay=frozen(root/'independent-preparation-replay-01')
    assert all(read(root/'prepared-07'/n)==read(root/'independent-preparation-replay-01'/n) for n in ['catalog.json','candidate-paths.json','public-contacts.json'])
    catalog=read(root/'prepared-07/catalog.json');policy=read(root/'prepared-07/policy.json');rows=[];failures=[];proofs=[]
    for run in runs:
        f=frozen(run);assert f['parent_preparation_digest']==prepared['digest'] and not read(run/'read-audit.json')['denied']
        proofs.append(dict(run=run.name,freeze_digest=f['digest']))
        for row in read(run/'cases.json'):
            if 'estimate_mad_ht' not in row:failures.append(row);continue
            case=run/(row['mode'].lower()+'-'+str(row['k']));assert row==read(case/'summary.json');rows.append(verify_case(case,policy,v,read(run/'cost-prices.json'),catalog))
    assert {(r['mode'],r['k']) for r in rows}=={(m,k) for m in ['COST','LENGTH'] for k in [1,2,3,4]},'EIGHT_CASES_REQUIRED'
    old=read(root/'prior-artifact-pins.json');assert all(sha(Path(p))==h for p,h in old.items())
    proof=dict(status='PASS',source_raw_rebuild_exact=True,independent_preparation_replay_exact=True,source_freeze=first['digest'],independent_rebuild_freeze=rebuild['digest'],prepared_freeze=prepared['digest'],independent_preparation_freeze=replay['digest'],run_freezes=proofs,cases=rows,failures=failures,prior_files_unchanged=len(old),manual_pm_coordinates_read_for_generation=False,full_network_global_optimum_claimed=False)
    dump(output,proof);print('AUTO_PM_INDEPENDENT_VERIFICATION_PASS',len(rows),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,required=True);p.add_argument('--runs',type=Path,nargs='+',required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args();verify(a.root,a.runs,a.output)
