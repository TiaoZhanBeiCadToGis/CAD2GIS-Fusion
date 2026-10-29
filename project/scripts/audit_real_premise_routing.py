"""Exercise customer-drop design against an actual immutable conversion."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
from cad2gis.design.workspace import DesignWorkspace


def main(phase, drawing, limit):
    delivery = PROJECT / 'data/cad_input/runs' / phase / drawing / 'delivery'
    workspace = DesignWorkspace.open(delivery)
    gpkg = next((delivery/'gpkg').glob('*.gpkg'))
    before = hashlib.sha256(gpkg.read_bytes()).hexdigest()
    inventory = workspace.analyze()
    selected = sorted(g.gap_id for g in inventory.gaps if g.kind.value == 'UNCONNECTED_PREMISE')
    if limit:
        selected = selected[:limit]
    rows = []
    for policy in ('REUSE_FIRST', 'SHORTEST_VALID'):
        if not selected:
            break
        scenario = workspace.generate_drop_scenario(selected, routing_options={'route_policy': policy})
        record = scenario.to_record()
        rows.append(dict(policy=policy, scenario=record))
    after = hashlib.sha256(gpkg.read_bytes()).hexdigest()
    assert before == after
    report = dict(phase=phase, drawing=drawing, sample_kind='RETAINED_ORIGINAL_DWG',
        gaps=dict(Counter(g.kind.value for g in inventory.gaps)), selected_gap_ids=selected,
        scenarios=rows, source_gpkg_sha256=before, source_facts_unchanged=True,
        engineering_approval=False, note=f'Functional candidate routing over {len(selected)} selected original-source gaps; no deployment approval.')
    output = PROJECT/'docs/evidence'/f'premise-routing-{drawing}-{phase}.json'
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n', encoding='utf8')
    print(json.dumps({k:v for k,v in report.items() if k not in ('scenarios','selected_gap_ids')}, ensure_ascii=False))
    for row in rows:
        print(row['policy'], row['scenario']['scenario_id'], 'candidates', len(row['scenario'].get('candidate_objects', [])),
              'blocked', len(row['scenario']['metadata']['blocked_gaps']))


if __name__ == '__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--phase',required=True)
    parser.add_argument('--drawing',default='ID-Lamteh-main');parser.add_argument('--limit',type=int,default=10);args=parser.parse_args()
    main(args.phase,args.drawing,args.limit)
