"""Adapt a frozen full design; no manual assets are accepted as inputs."""
import argparse
import csv
import json
from pathlib import Path
import sys

WORK=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(WORK))
from cad2gis.design.independent_runs import check_freeze,verify_generated_run,read,dump,sha
from cad2gis.design.eight_layer_output import adapt_design


def export(run,output,namespace,outside_mode=None):
    run,output=Path(run),Path(output)
    frozen=check_freeze(run)
    value=read(run/'input.json')
    verified=verify_generated_run(run,value)
    package=adapt_design(value,read(run/'catalog.json'),read(run/'result.json'),namespace=namespace,outside_mode=outside_mode)
    if check_freeze(run)!=frozen:raise ValueError('EIGHT_LAYER_SOURCE_CHANGED')
    output.mkdir(parents=True,exist_ok=False)
    dump(output/'design-records.json',package)
    dump(output/'independent-verification.json',verified)
    dump(output/'audit.json',dict(quality=package['quality'],pending=package['pending'],
        freeze_digest=frozen['freeze_digest'],source_input_digest=value['input_digest'],
        field_schema_source='config/layer_fields.json: official workbook plus recorded corrections',
        strict_official_acceptance=False))
    dump(output/'field-evidence.json',package['field_evidence'])
    dump(output/'schema.json',package['schema'])
    for name,rows in package['relationships'].items():
        dump(output/(name+'.json'),rows)
        if rows:
            with (output/(name+'.csv')).open('w',encoding='utf-8-sig',newline='') as f:
                writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader()
                for row in rows:writer.writerow({k:json.dumps(v,ensure_ascii=False) if isinstance(v,(dict,list)) else v for k,v in row.items()})
    dump(output/'source-pins.json',dict(source_run=str(run.resolve()),freeze_digest=frozen['freeze_digest'],
        pins={n:sha(run/n) for n in frozen['pins']},
        schema_pins={str(p.relative_to(WORK)):sha(p) for p in [WORK/'config/layer_fields.json',WORK/'config/morocco_template_schema.json',WORK/'config/field_truncation_aliases.json',WORK/'data/reference/field_specs/图层表字段说明和数据校验规则.xlsx']}))
    print(dict(status='PROVISIONAL_ADAPTED',counts=package['quality']['counts'],null_geometry=package['quality']['null_geometry'],
        missing_required=package['quality']['missing_required_count']),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('run','output'):p.add_argument('--'+name,type=Path,required=True)
    p.add_argument('--namespace',required=True)
    p.add_argument('--outside-mode',choices=['SOUTERRAIN','AERIEN','FACADE'])
    a=p.parse_args();export(a.run,a.output,a.namespace,a.outside_mode)
