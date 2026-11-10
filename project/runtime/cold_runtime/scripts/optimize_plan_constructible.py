"""Bounded fixed-optical-topology proposals from the actually pinned G53 cases.

The source snapshot is provenance, not a canonical solver freeze or an
independent proof for changed geometry. A separate alignment replay is needed.
"""
import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys
import time

WORK=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(WORK))
from cad2gis.scene.models import fingerprint
from cad2gis.design.independent_runs import read,dump


def snapshot_parent(paths):
    pins={str(Path(p).resolve()):hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in paths}
    value=dict(status='PINNED_PARENT_SOURCE_SNAPSHOT',pins=pins,canonical_case_freeze=False,independent_alignment_proof=False)
    value['digest']=fingerprint(value)
    return value


def verify_snapshot(snapshot):
    for path,digest in snapshot['pins'].items():
        if hashlib.sha256(Path(path).read_bytes()).hexdigest()!=digest:raise ValueError('CONSTRUCTIBLE_PARENT_CHANGED:'+path)
    expected=deepcopy(snapshot);digest=expected.pop('digest')
    if fingerprint(expected)!=digest:raise ValueError('CONSTRUCTIBLE_PARENT_SNAPSHOT_DIGEST')


def load_bundle(case,mode):
    case=Path(case).resolve()
    names=['static-catalog.json','transport.json','sites.json','assignment.json','summary.json','independent-verification.json']
    paths=[case/n for n in names]
    paths += [case/f'pm-{j}/{n}.json' for j in (1,2) for n in ['input','rules','prices','catalog','result']]
    frozen=snapshot_parent(paths)
    proof=read(case/'independent-verification.json')
    if proof.get('status')!='PASS':raise ValueError('CONSTRUCTIBLE_PARENT_OPTICAL_PROOF_REQUIRED')
    return dict(static_catalog=read(case/'static-catalog.json'),transport=read(case/'transport.json'),
        cases={mode:[{n:read(case/f'pm-{j}/{n}.json') for n in ['input','rules','prices','catalog','result']} for j in (1,2)]},
        anchors=[dict(node=r['node']) for r in read(case/'sites.json')],sites=read(case/'sites.json'),
        assignment=read(case/'assignment.json'),parent_freeze=frozen,parent_case=str(case))


def measured_routes(bundle,mode):
    from cad2gis.design.construction_alignment import catalog_from_record,bend_count,selected_chains,free_ground
    from cad2gis.design.eight_layer_output import _line_geometry
    from shapely.ops import unary_union
    base=catalog_from_record(bundle['static_catalog']);used=set();cable_m=0.;bends=0;sharp=0
    protected={base.problem['root'],*[r['node'] for r in bundle['anchors']]}
    for model in bundle['cases'][mode]:
        cat=catalog_from_record(model['catalog']);p=cat.problem;result=model['result'];arcs={r['arc_id']:r for r in p['arcs']}
        protected.update(result['solution']['devices']);protected.update(r['node'] for r in p['demands'].values())
        for key in result['solution']['cables']:
            arc=arcs[key]
            if arc.get('kind')=='INDOOR_PASS_THROUGH':continue
            g=_line_geometry(p,cat.points,cat.geometries,arc)
            cable_m+=g.length;bends+=bend_count(g);sharp+=bend_count(g,angle_deg=70.)
            used.update(arc['carriers'])
    for arc in bundle['transport']['segments']:
        g=_line_geometry(base.problem,base.points,base.geometries,arc)
        cable_m+=g.length;bends+=bend_count(g);sharp+=bend_count(g,angle_deg=70.);used.update(arc['carriers'])
    union=unary_union([base.geometries[k] for k in used])
    chains=selected_chains(base,used,protected,free_ground(base))
    return dict(cable_m=cable_m,civil_m=union.length,cable_bends_15deg=bends,cable_bends_70deg=sharp,
        physical_chain_bends_15deg=sum(bend_count(r['geometry']) for r in chains),
        physical_chain_bends_70deg=sum(bend_count(r['geometry'],angle_deg=70.) for r in chains),
        selected_carriers=sorted(used),selected_chain_count=len(chains))


def run(case,mode,output):
    from cad2gis.design.construction_alignment import refine_bundle
    started=time.monotonic();output=Path(output).resolve();output.mkdir(parents=True,exist_ok=False)
    bundle=load_bundle(case,mode);dump(output/'parent-bundle.json',bundle);dump(output/'parent-pin-ledger.json',bundle['parent_freeze'])
    def progress(row):
        row=dict(row,elapsed_seconds=time.monotonic()-started)
        with (output/'progress.jsonl').open('a',encoding='utf8') as f:f.write(json.dumps(row,ensure_ascii=True)+'\n')
        print(json.dumps(row,ensure_ascii=True),flush=True)
    before=measured_routes(bundle,mode);progress(dict(phase='PINNED_PARENT_MEASURED',measurements=before))
    answer=refine_bundle(bundle,progress)
    after_bundle=dict(bundle,static_catalog=answer['static_catalog'],cases=answer['cases'],transport=answer['transport'])
    after=measured_routes(after_bundle,mode)
    verify_snapshot(bundle['parent_freeze'])
    for name,value in [('static-catalog.json',answer['static_catalog']),('transport.json',answer['transport']),
                       ('sites.json',bundle['sites']),('assignment.json',bundle['assignment']),('pm-models.json',answer['cases'][mode])]:dump(output/name,value)
    for j,model in enumerate(answer['cases'][mode],1):
        folder=output/f'pm-{j}';folder.mkdir()
        for name,value in model.items():dump(folder/(name+'.json'),value)
    refinement={k:v for k,v in answer.items() if k not in {'static_catalog','cases','transport'}}
    refinement.update(status='PROPOSED_FIXED_TOPOLOGY_ALIGNMENT',parent_snapshot_digest=bundle['parent_freeze']['digest'],
        requires_independent_alignment_replay=True,parent_proof_applicable_to_new_geometry=False)
    dump(output/'refinement.json',refinement)
    summary=dict(status='PROPOSED_FIXED_TOPOLOGY_ALIGNMENT',mode=mode,parent_case=str(Path(case).resolve()),before=before,after=after,
        accepted_chain_count=len(answer['accepted']),elapsed_seconds=time.monotonic()-started,
        optical_topology_fixed=True,PM_assignment_fixed=True,SITE_coordinates_fixed=True,
        parent_optical_proof_scope='ORIGINAL_FROZEN_GEOMETRY_ONLY',independent_alignment_replay_required=True)
    dump(output/'before-after.json',summary)
    dump(output/'candidate-pin-ledger.json',snapshot_parent([p for p in output.rglob('*.json') if p.name!='candidate-pin-ledger.json']))
    progress(dict(phase='CONSTRUCTIBLE_PROPOSAL_FINISHED',accepted_chains=len(answer['accepted']),before=before,after=after))
    print('CONSTRUCTIBLE_PROPOSAL_FINISHED',len(answer['accepted']),flush=True)
    return summary


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('case','output'):parser.add_argument('--'+name,type=Path,required=True)
    parser.add_argument('--mode',choices=['COST','LENGTH'],required=True)
    args=parser.parse_args();run(args.case,args.mode,args.output)
