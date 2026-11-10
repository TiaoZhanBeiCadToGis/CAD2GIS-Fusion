"""Stage only source-bound survey/imagery interpretation for independent design."""
import argparse
import json
from pathlib import Path
import sys
WORK=Path(__file__).resolve().parents[1];sys.path.insert(0,str(WORK))
from cad2gis.design.ground_interpretation import stage_ground_interpretation
from cad2gis.design.independent_runs import read,dump,sha


def stage(base,specification,imagery_meta,image,output):
    base,specification,imagery_meta,image,output=map(Path,[base,specification,imagery_meta,image,output])
    meta=read(imagery_meta)
    if sha(image)!=meta['sha256']:raise ValueError('GROUND_ACTUAL_IMAGE_SHA256')
    value,audit=stage_ground_interpretation(read(base),read(specification),meta)
    output.mkdir(parents=True,exist_ok=False)
    dump(output/'input.json',value);dump(output/'ground-interpretation-audit.json',audit)
    for name in ['rules.json','prices.json']:dump(output/name,read(base.parent/name))
    dump(output/'ground-source-pins.json',{str(p.resolve()):sha(p) for p in [base,specification,imagery_meta,image]})
    print(json.dumps(dict(status='STAGED_IMAGE_INTERPRETED_GROUND',buildings=len(value['premises']),
        units=value['total_units'],alignment=audit['alignment']['status'],survey_grade=False),ensure_ascii=False))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for name in ['base','specification','imagery-meta','image','output']:p.add_argument('--'+name,type=Path,required=True)
    a=p.parse_args();stage(a.base,a.specification,a.imagery_meta,a.image,a.output)
