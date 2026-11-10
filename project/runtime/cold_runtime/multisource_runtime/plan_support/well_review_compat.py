"""Current indoor terminal compatibility, isolated from the frozen engine."""
from pathlib import Path
from copy import deepcopy
from collections import Counter
import sys,types,json,hashlib,shutil,os
from shapely.geometry import shape,mapping
from shapely.ops import transform
from pyproj import Transformer
ROOT=Path(os.environ.get('FIBERWEAVE_PROJECT_ROOT',str(Path(__file__).resolve().parents[2])))
WORK=Path(os.environ.get('FIBERWEAVE_SOLVER_ENGINE',str(ROOT/'.worktrees/g0-contracts-20261014/project')))
sys.path.insert(0,str(WORK))

def physical_with_terminal_anchors(package,quote):
    models={(r['layer'],r['code']):r['model_id'] for r in package['relationships']['model_codes']}
    metric=package['physical_design'].get('metric_crs','EPSG:32629')
    project=Transformer.from_crs(package['crs'],metric,always_xy=True).transform
    points={models['PTECH',r['properties']['CODE']]:dict(type=r['properties']['TYPE'],geometry=mapping(transform(project,shape(r['geometry'])))) for r in package['layers']['PTECH']}
    terminal_codes={r['properties'][f] for r in package['layers']['INFRASTRUCTURE'] for f in ('ORIGINE','EXTREMITE') if ('IMB',r['properties'][f]) in models}
    for r in package['layers']['IMB']:
        code=r['properties']['CODE']
        if code in terminal_codes:points[models['IMB',code]]=dict(type='IMB',geometry=mapping(transform(project,shape(r['geometry']))),fixed_terminal=True)
    def endpoint(code):return models['PTECH',code] if ('PTECH',code) in models else models['IMB',code]
    links=[]
    for r in package['layers']['INFRASTRUCTURE']:
        p=r['properties'];line=transform(project,shape(r['geometry']))
        links.append(dict(link_id=models['INFRASTRUCTURE',p['CODE']],from_id=endpoint(p['ORIGINE']),to_id=endpoint(p['EXTREMITE']),geometry=mapping(line),length_m=line.length,source_carriers=[dict(parent_code=p['CODE'])]))
    return dict(status='PASS',points=points,links=links,metric_crs=metric,policy=dict(max_span_m=package['physical_design'].get('policy',{}).get('max_pull_span_m',100.)),counts=dict(Counter(r['type'] for r in points.values() if r['type']!='IMB')),civil_m=quote['civil_unique_m'],cost=deepcopy(package['physical_design']['cost']),optical_splices_created=False)

def load_compat_module(filename,name,replacements):
    path=WORK/'cad2gis/design'/filename;source=path.read_text('utf8')
    for before,after,count in replacements:
        if source.count(before)!=count:raise ValueError('FROZEN_ENGINE_CHANGED:'+filename+':'+before[:60])
        source=source.replace(before,after)
    module=types.ModuleType(name);module.__file__=str(path);module.__package__='cad2gis.design'
    exec(compile(source,str(path)+' [current-terminal compatibility]','exec'),module.__dict__)
    return module

def review(folder,seconds=55,maxpairs=30):
    from audit_constraints import audit,CONTRACT,read,dump
    from constraint_gate import bind_proof
    folder=Path(folder);p=read(folder/'design-records.json');mode=p['goal_candidate']['mode_generated']
    trial=next(parent for parent in [folder,*folder.parents] if (parent/'all-portals.json').exists())
    profile=read(trial/'inputs/source-profile.json') if (trial/'inputs/source-profile.json').exists() else read(trial/'TWO/inputs/source-profile.json')
    raw_paths=[trial/'graph/raw-road-catalog.json',trial/'graph-01/raw-road-catalog.json',trial/'TWO/graph/raw-road-catalog.json']
    raw=read(next(path for path in raw_paths if path.exists()))
    shared=load_compat_module('shared_well_optimization.py','cad2gis.design._current_terminal_shared',[
        ("for layer in ('SITE','BOITE')", "for layer in ('SITE','BOITE','IMB')",2),
        ("point_codes={k:models['PTECH',k] for k in parent_physical['points']}","point_codes={k:(models['PTECH',k] if ('PTECH',k) in models else models['IMB',k]) for k in parent_physical['points']}",1)])
    shared.POINT_PRICES=dict(shared.POINT_PRICES,IMB=0.)
    native_export=shared.package_from_shared_wells
    def export(parent,physical,candidate,profile):
        candidate=deepcopy(candidate);candidate['counts'].pop('IMB',None)
        out,result=native_export(parent,physical,candidate,profile)
        # These are immutable source route geometries, irrespective of the
        # optimizer's internal zero-price terminal anchor representation.
        for layer,field in [('CABLE','MODE_POSE'),('INFRASTRUCTURE','TYPE')]:
            old={r['properties']['CODE']:r['geometry'] for r in parent['layers'][layer] if r['properties'][field]=='COLONNE MONTANTE'}
            new={r['properties']['CODE']:r['geometry'] for r in out['layers'][layer] if r['properties'][field]=='COLONNE MONTANTE'}
            if old!=new:raise ValueError('FIXED_SOURCE_INDOOR_GEOMETRY_CHANGED')
        return out,result
    engine=load_compat_module('goal_well_review.py','cad2gis.design._current_terminal_well',[
        ('candidate_quote = verify_and_quote(proposed)','candidate_quote = verify_and_quote(proposed)\n                validate_all_hard_constraints(proposed)',1)])
    engine._physical=physical_with_terminal_anchors
    engine.optimize_shared_wells=shared.optimize_shared_wells;engine.package_from_shared_wells=export
    counter=[0]
    def check(candidate):
        counter[0]+=1;dest=folder/'well-transactions'/str(counter[0]);dest.mkdir(parents=True)
        dump(dest/'design-records.json',candidate);shutil.copy2(folder/'network.json',dest/'network.json')
        result=audit(dest)
        failed={k:v for k,v in result['categories'].items() if k!='8' and v not in ('PASS','PASS_WITH_DISCLOSED_GAPS')}
        if failed:raise ValueError('WELL_TRANSACTION_HARD_CONSTRAINT:'+str(failed))
    engine.validate_all_hard_constraints=check
    def event(value):print(json.dumps({'well_review':value},ensure_ascii=False),flush=True)
    out,ledger=engine.review_goal_wells(p,mode,raw,profile,seconds=seconds,maxpairs=maxpairs,on_progress=event)
    dump(folder/'well-review-ledger.json',ledger)
    # Every currently remaining pair must have an explicit decision, not a
    # budget placeholder. A failed compatibility case stays visibly pending.
    incomplete=[r for r in ledger['pairs'] if r['status']=='BOUNDED']
    compatible=not any("('PTECH'," in str(r.get('reason','')) for r in ledger['pairs'])
    out.pop('goal_well_review',None)
    dump(folder/'design-records.json',out)
    q=engine.verify_and_quote(out);dump(folder/'verification.json',q)
    account=dict(total_mad=sum(q['cost_components'].values()),cost_components_mad=q['cost_components'],cable_field_m=sum(r['properties']['LONGUEUR'] for r in out['layers']['CABLE']),infra_field_m=sum(r['properties']['LONGUEUR'] for r in out['layers']['INFRASTRUCTURE']),contingency_fraction=0)
    account['joint_field_m']=account['cable_field_m']+account['infra_field_m'];dump(folder/'accounting.json',account)
    proof=bind_proof({'completed':not incomplete and compatible,'mode':mode,'ledger_file':'well-review-ledger.json','accepted_count':ledger['accepted_count'],'attempted_pairs':ledger['attempted_pairs'],'remaining_pair_count':ledger['remaining_pair_count'],'fixed_indoor_terminals_are_not_ptech':True,'official_acceptance':False},out,hashlib.sha256(CONTRACT.read_bytes()).hexdigest())
    dump(folder/'constraint-well-review.json',proof)
    return proof
