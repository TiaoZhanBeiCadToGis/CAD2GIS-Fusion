"""Independent source reconstruction and multi-PM global conservation checks."""
from collections import Counter
from copy import deepcopy
import json,math,sys,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from cad2gis.scene.models import fingerprint
from cad2gis.design.independent_runs import read,dump,sha


def verify_case_selection(expected,reported,selected):
    if expected!=reported or any(not math.isclose(r['objective_m'],r['civil_m']+r['cable_m'],abs_tol=1e-6) for r in expected):
        raise ValueError('CASE_SUMMARY_BINDING')
    chosen=min(expected,key=lambda r:(r['objective_m'],r['bound']))
    if selected!=chosen:raise ValueError('CASE_SELECTION_BINDING')
    return chosen


def check_pm_attachment_counts(incoming_transport,outgoing_transport,distribution,*,outlet_bound=8):
    total=incoming_transport+outgoing_transport+distribution
    if incoming_transport!=1 or distribution>outlet_bound or total>outlet_bound+1:
        raise ValueError('GLOBAL_PM_ATTACHMENTS')
    return dict(incoming_transport=incoming_transport,outgoing_transport=outgoing_transport,distribution=distribution,total=total,
                max_total_research=outlet_bound+1,scope='Distribution logical root profile is section-local; global PM counts transport too',manufacturer_confirmed=False)


def verify_global_pm_attachments(run):
    transport=read(run/'transport.json');anchors=read(run/'anchors.json');rules=read(run/'rules.json');counts={}
    for bound in rules['pm_hierarchy']['downstream_cases']:
        rows=[]
        for j,anchor in enumerate(anchors,1):
            d=run/('downstream-'+str(bound))/('pm-'+str(j));c=read(d/'catalog.json');r=read(d/'result.json');aa={a['arc_id']:a for a in c['problem']['arcs']}
            n=anchor['node'];incoming=sum(s['to_node']==n for s in transport['segments']);outgoing=sum(s['from_node']==n for s in transport['segments'])
            distribution=sum(aa[k]['from_node']==n for k in r['solution']['cables'])
            rows.append(dict(pm=j,**check_pm_attachment_counts(incoming,outgoing,distribution,outlet_bound=rules['root_outlets'])))
        counts[str(bound)]=rows
    return counts


def verify_recorded_summaries(run):
    from cad2gis.design.echo.facility_optical import check_facility
    from shapely.geometry import shape
    from shapely.ops import unary_union
    base=read(run/'static-catalog.json');geoms={k:shape(g) for k,g in base['geometries'].items()}
    transport=read(run/'transport.json');expected=[]
    for bound in read(run/'rules.json')['pm_hierarchy']['downstream_cases']:
        case=run/('downstream-'+str(bound));records=[];keys=set()
        for j in (1,2):
            d=case/('pm-'+str(j));c=read(d/'catalog.json');r=read(d/'result.json');v=read(d/'input.json')
            checked=check_facility(c['problem'],r['solution'])
            if checked['status']!='PASS' or checked!=r['check']:raise ValueError('SUMMARY_CANONICAL_ORACLE')
            records.append(dict(pm=j,units=v['total_units'],cable_m=checked['budget']['cable_m'],civil_m=checked['budget']['civil_m'],pbo=len(r['solution']['pbos']),bpe=len(r['solution']['devices'])))
            keys.update(checked['budget']['selected_carriers'])
        keys.update(k for s in transport['segments'] for k in s['carriers'])
        civil=unary_union([geoms[k] for k in sorted(keys)]).length
        cable=sum(r['cable_m'] for r in records)+sum(s['length_m'] for s in transport['segments'])
        row=dict(bound=bound,pm=records,cable_m=cable,civil_m=civil,objective_m=cable+civil,selected_carriers=sorted(keys))
        if row!=read(case/'summary.json'):raise ValueError('CASE_SUMMARY_ORACLE_BINDING')
        expected.append(row)
    verify_case_selection(expected,read(run/'cases.json'),read(run/'selection.json'))
    return expected


def complete_after_raw(run,raw_report,output):
    """Bind the already rebuilt frozen facts to separately reconstructed selection.

    Preserve the raw proof unchanged. Both gates must name the same freeze.
    """
    frozen=check_freeze(run);proof=read(raw_report)
    if proof.get('status')!='PASS' or not proof.get('raw_source_graph_rebuilt') or proof['freeze_digest']!=frozen['digest']:
        raise ValueError('RAW_REBUILD_PROOF_BINDING')
    summaries=verify_recorded_summaries(run)
    pm_ports=verify_global_pm_attachments(run)
    if frozen!=check_freeze(run):raise ValueError('FREEZE_CHANGED_DURING_FINAL_GATE')
    final=deepcopy(proof);final['case_summaries_independently_reconstructed']=True
    final['selection_independently_bound_to_oracles']=True
    final['raw_rebuild_proof_sha256']=sha(raw_report)
    final['summary_gate_source_sha256']=sha(Path(__file__))
    final['authoritative_summary_objectives']={str(r['bound']):r['objective_m'] for r in summaries}
    final['global_pm_attachment_check']=dict(status='PASS',cases=pm_ports)
    dump(output,final);print('FINAL_SELECTION_GATE_PASS',final['authoritative_summary_objectives'],flush=True)


def check_freeze(run):
    f=read(run/'freeze.json');copy=deepcopy(f);digest=copy.pop('digest')
    assert fingerprint(copy)==digest,'FREEZE_DIGEST'
    for name,h in f['pins'].items():assert sha(run/name)==h,('FREEZE_FILE',name)
    assert read(run/'read-audit.json')['denied']==[],'IO_DENIAL'
    s=read(run/'supervisor.json');assert s['worker_exitcode']==0 and not s['hard_timeout'],'SUPERVISOR'
    return f


def verify(run,output,wait_for_freeze=False):
    from research_pm_hierarchy import prepare_static
    from cad2gis.design.pm_hierarchy import district_catalog,sub_input,rehash
    from cad2gis.design.echo.facility_optical import check_facility
    from cad2gis.design.eight_layer_output import _line_geometry
    from shapely.geometry import shape,Point
    from shapely.ops import unary_union
    started=time.monotonic()
    initial_pins={n:sha(run/n) for n in ['input.json','rules.json','prices.json']}
    frozen=check_freeze(run) if (run/'freeze.json').is_file() and (run/'supervisor.json').is_file() else None
    if frozen is None and not wait_for_freeze:raise ValueError('UNFROZEN_RUN')
    value,rules,prices=[read(run/n) for n in ['input.json','rules.json','prices.json']]
    print('INDEPENDENT_RAW_GRAPH_REBUILD_START',flush=True)
    base,pms,anchors,groups,transport=prepare_static(value,rules,prices,lambda r:print(json.dumps(r),flush=True))
    while frozen is None:
        if (run/'freeze.json').is_file() and (run/'supervisor.json').is_file():frozen=check_freeze(run);break
        if time.monotonic()-started>2400:raise TimeoutError('WAIT_FOR_FROZEN_CANDIDATE')
        print('RAW_REBUILD_READY_WAITING_FOR_FROZEN_CANDIDATE',flush=True);time.sleep(10.)
    assert initial_pins=={n:sha(run/n) for n in initial_pins},'GENERATION_INPUT_CHANGED'
    assert fingerprint(base.to_record())==fingerprint(read(run/'static-catalog.json')),'STATIC_SOURCE_REBUILD'
    assert anchors==read(run/'anchors.json') and groups==read(run/'assignment.json') and transport==read(run/'transport.json'),'HIERARCHY_REBUILD'
    # All geometry is from the source graph, not copied manual traces.
    for edge in base.problem['carriers']:
        g=base.geometries[edge['carrier_id']]
        assert math.isclose(g.length,edge['length_m'],abs_tol=1e-6),'CARRIER_LENGTH'
        assert Point(g.coords[0]).distance(base.points[edge['from_node']])<1e-6,'CARRIER_FROM'
        assert Point(g.coords[-1]).distance(base.points[edge['to_node']])<1e-6,'CARRIER_TO'
    cases=[]
    for bound in rules['pm_hierarchy']['downstream_cases']:
        case=run/('downstream-'+str(bound));checks=[];seen=set();selected=set();measured=0.;boxcount=Counter()
        for j,(pm,anchor) in enumerate(zip(pms,anchors)):
            target=case/('pm-'+str(j+1));v=read(target/'input.json');r=read(target/'result.json');c=read(target/'catalog.json');sr=read(target/'rules.json')
            owned={k for k,x in groups['assignment'].items() if x==j}
            assert not seen&owned;seen|=owned
            assert v==sub_input(value,pm,owned),'DISTRICT_INPUT'
            expected_rules=deepcopy(rules);expected_rules.pop('pm_hierarchy');expected_rules['branch_outlets']=bound
            expected_rules['engineering']['branch_cable_profiles']['BPE_RESEARCH'].update(profile_id='RESEARCH_BPE_'+str(bound)+'_DOWNSTREAM',max_downstream=bound,max_total=bound+1)
            expected_rules['routing_search']['seconds']=rules['pm_hierarchy']['seconds_per_pm']
            assert sr==expected_rules and prices==read(target/'prices.json'),'DISTRICT_RULES_PRICE'
            rebuilt=district_catalog(base,v,anchor['node'],owned,sr);record=rebuilt.to_record()
            for k in set(record)-{'problem','catalog_digest'}:assert fingerprint(record[k])==fingerprint(c[k]),('DISTRICT_FACT',k)
            for k in set(record['problem'])-{'arcs'}:assert fingerprint(record['problem'][k])==fingerprint(c['problem'][k]),('DISTRICT_MODEL',k)
            aa={a['arc_id']:a for a in c['problem']['arcs']}
            assert all(aa.get(a['arc_id'])==a for a in rebuilt.problem['arcs']),'STATIC_ARCS'
            binding=deepcopy(c);digest=binding.pop('catalog_digest')
            assert fingerprint(binding)==digest==r['catalog_digest'],'CATALOG_DIGEST'
            check=check_facility(c['problem'],r['solution']);assert check['status']=='PASS' and check==r['check'],'ORACLE'
            units=Counter()
            for d in c['problem']['demands'].values():units[d['building']]+=d['units']
            assert dict(units)=={k:base.demand_index[k]['units'] for k in owned},'DISTRICT_DEMAND'
            assert set(r['outcomes'])==owned and sum(x['units'] for x in r['outcomes'].values())==v['total_units'],'OUTCOMES'
            specs={s['spec_id']:s for s in c['problem']['cable_specs']}
            for key,spec in r['solution']['cables'].items():
                load=check['budget']['cable_loads'][key]
                assert specs[spec]['capacity']==min(s['capacity'] for s in specs.values() if s['capacity']>=load),'MIN_CORE_SPEC'
                g=_line_geometry(c['problem'],base.points,base.geometries,aa[key])
                if g is not None:assert math.isclose(g.length,aa[key]['length_m'],abs_tol=1e-5);measured+=g.length
            selected.update(check['budget']['selected_carriers']);boxcount.update(pbo=len(r['solution']['pbos']),bpe=len(r['solution']['devices']))
            checks.append(dict(pm=j+1,buildings=len(owned),units=v['total_units'],oracle='PASS',cable_m=check['budget']['cable_m']))
        assert seen==set(value['source_premise_ids']) and sum(x['units'] for x in checks)==value['total_units'],'GLOBAL_COVERAGE'
        for seg in transport['segments']:
            assert int(seg['spec_id'][2:])>=seg['cores'],'TRANSPORT_CAPACITY'
            g=_line_geometry(base.problem,base.points,base.geometries,seg)
            assert math.isclose(g.length,seg['length_m'],abs_tol=1e-5),'TRANSPORT_GEOMETRY'
            selected.update(seg['carriers']);measured+=g.length
        assert transport['shared_trunk_cores']<=rules['branch_capacity'],'TRANSPORT_JUNCTION_CAPACITY'
        summary=read(case/'summary.json');union=unary_union([base.geometries[k] for k in sorted(selected)])
        assert sorted(selected)==summary['selected_carriers'],'GLOBAL_SELECTED'
        assert math.isclose(union.length,summary['civil_m'],abs_tol=1e-6) and math.isclose(measured,summary['cable_m'],abs_tol=1e-5),'GLOBAL_LENGTHS'
        axes=base.access_evidence['__surface__']['reviewed_corridor_axes'];assert len(axes)==35 and all(a['root_connected'] and a['axis_free_ground'] for a in axes.values()),'CORRIDORS35'
        cases.append(dict(bound=bound,pm=checks,units=value['total_units'],buildings=len(seen),cable_m=measured,civil_m=union.length,boxes=dict(boxcount),all35_root_connected=True))
    verify_recorded_summaries(run)
    pm_ports=verify_global_pm_attachments(run)
    assert check_freeze(run)==frozen
    result=dict(status='PASS',freeze_digest=frozen['digest'],raw_source_graph_rebuilt=True,source_sites=3,pm_service_partition_independently_rebuilt=True,
        case_summaries_independently_reconstructed=True,selection_independently_bound_to_oracles=True,
        global_pm_attachment_check=dict(status='PASS',cases=pm_ports),
        manual_or_previous_solution_used_as_seed=False,generation_io_denials=0,cases=cases,transport_cores=transport['core_demand'],elapsed_s=time.monotonic()-started,
        assumptions=rules['pm_hierarchy'],global_optimum_claimed=False,construction_grade=False,
        limits=['1:32 is a study assumption; source splitter products and optical budget unconfirmed','Downstream service-unit proxy and PBO reserve retained; full BO distribution reserve and PM space dimensions not certified','Indoor cable geometry unmeasured; same visible outdoor scope','PM total attachment allowance: eight distribution outlets plus one transport input, research assumption'])
    dump(output,result);print(json.dumps(result),flush=True)


if __name__=='__main__':
    if sys.argv[1]=='--complete-after-raw':complete_after_raw(*map(Path,sys.argv[2:5]))
    else:verify(Path(sys.argv[1]),Path(sys.argv[2]),'--wait-for-freeze' in sys.argv[3:])
