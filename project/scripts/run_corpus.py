"""Sequential train/test runs through the same worker as Web and QGIS."""
from pathlib import Path
import argparse,json,sys
PROJECT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(PROJECT))
from cad2gis.corpus import run_corpus
if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--dataset',type=Path,default=PROJECT/'data/cad_input')
    p.add_argument('--phase',default='baseline')
    p.add_argument('--ids',nargs='*')
    p.add_argument('--split',choices=['train','test'],help='Select the historical frozen split; does not imply blind evaluation.')
    p.add_argument('--timeout',type=int,default=1200)
    a=p.parse_args()
    if a.split:
        candidates=[r['id'] for r in json.loads((a.dataset/'dataset.json').read_text(encoding='utf8'))['records'] if r['split']==a.split]
        a.ids=[sid for sid in candidates if not a.ids or sid in a.ids]
        if not a.ids:p.error('No samples match --split and --ids')
    run_corpus(a.dataset,a.phase,a.ids,a.timeout)
