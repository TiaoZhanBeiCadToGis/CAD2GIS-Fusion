"""Strict 141-field Indonesia review projection with reversible code aliases.

Full source values live beside the GIS; official-width identifiers and references
are normalized together. Neither the conversion baseline nor earlier proposals
are overwritten.
"""
from pathlib import Path
from copy import deepcopy
from collections import Counter
import sys,json,hashlib,re,argparse,shutil,math
WORK=Path(__file__).resolve().parents[1];sys.path.insert(0,str(WORK))
from cad2gis.design.eight_layer_output import load_schema

REFERENCES={'CODE','ORIGINE','EXTREMITE','CABLE_AMONT','CODE_INFRA','CODE_PTC','BPE_CODE','REF_PM','REF_SRO','REF_NRO'}


def strict_projection(package):
    result=deepcopy(package);schema=load_schema();result['schema']=schema;aliases={};alias_rows=[];changes=[]
    def alias(code):
        match=re.fullmatch(r'IDN-GOR-BAT-(\d+)',code)
        if match and len('IDN-IMB-'+match[1])<=20:return 'IDN-IMB-'+match[1]
        if code.startswith('CDI-IDN-GOR-') and len('CDI-'+code[12:])<=20:return 'CDI-'+code[12:]
        return code.split('-')[0][:3]+'-I-'+hashlib.sha256(code.encode()).hexdigest()[:12].upper()
    for layer,rows in result['layers'].items():
        for row in rows:
            code=row['properties'].get('CODE')
            if code is not None and len(str(code).encode('utf8'))>20:
                aliases[code]=alias(code);alias_rows.append(dict(layer=layer,original_code=code,delivery_code=aliases[code],reason='OFFICIAL_REFERENCE_FIELD_LIMIT_20_BYTES'))
    all_old={row['properties']['CODE'] for rows in result['layers'].values() for row in rows}
    if len(set(aliases.values()))!=len(aliases) or set(aliases.values())&(all_old-set(aliases)):raise ValueError('STRICT_ALIAS_COLLISION')
    for layer,rows in result['layers'].items():
        for index,row in enumerate(rows):
            props=row['properties'];original_code=props['CODE']
            for field,meta in schema[layer].items():
                value=props.get(field);old=deepcopy(value);rule=None
                if field in REFERENCES and value in aliases:value=aliases[value];rule='REVERSIBLE_BUSINESS_CODE_ALIAS'
                if layer=='PTECH' and field=='TYPE' and value=='POTEAU' and str(original_code).startswith('PTC-DES-'):
                    value='APPUI';rule='SIMULATED_POLE_OFFICIAL_SUPPORT_CLASS'
                if layer=='PTECH' and field=='TYPE_APPUI' and value not in (None,'NA','NR'):
                    value='NR';rule='UNMAPPED_SOURCE_SUPPORT_CATEGORY_PENDING_REVIEW'
                if isinstance(value,str) and meta['type']=='Integer':
                    if not re.fullmatch(r'[+-]?\d+',value):raise ValueError('STRICT_INTEGER_SOURCE_CONFLICT:'+layer+'.'+field)
                    value=int(value);rule='NUMERIC_STORAGE_REPRESENTATION'
                if isinstance(value,float) and meta['type']=='Integer':
                    if not math.isfinite(value) or not value.is_integer():raise ValueError('STRICT_INTEGER_SOURCE_CONFLICT:'+layer+'.'+field)
                    value=int(value);rule='LOSSLESS_INTEGRAL_FLOAT_TO_OFFICIAL_INTEGER'
                if isinstance(value,str) and meta['type']=='Text' and len(value.encode('utf8'))>meta['width']:
                    if field in REFERENCES:raise ValueError('STRICT_UNRESOLVED_REFERENCE_WIDTH:'+layer+'.'+field)
                    value=value.encode('utf8')[:meta['width']].decode('utf8',errors='ignore');rule='OFFICIAL_WIDTH_PROJECTION_FULL_ORIGINAL_IN_AUDIT'
                props[field]=value
                if value!=old or type(value) is not type(old):changes.append(dict(layer=layer,row=index,original_code=original_code,delivery_code=props['CODE'],field=field,original_value=old,delivery_value=value,rule=rule))
            if row['geometry']!=package['layers'][layer][index]['geometry']:raise ValueError('STRICT_PROJECTION_GEOMETRY_CHANGED')
    for name,rows in result.get('relationships',{}).items():
        for row in rows:
            for k,v in row.items():
                if isinstance(v,str) and v in aliases:row[k]=aliases[v]
    for row in result.get('identity_map',[]):
        if row.get('code') in aliases:row['original_code']=row['code'];row['code']=aliases[row['code']]
    for row in result.get('planned_core_reservations',[]):
        if row.get('cable_code') in aliases:row['cable_code']=aliases[row['cable_code']]
    changed={(c['layer'],c['original_code'],c['field']):c for c in changes}
    for e in result.get('field_evidence',[]):
        old_code=e['code'];change=changed.get((e['layer'],old_code,e['field']))
        if change:e.update(original_value=change['original_value'],value=change['delivery_value'],rule_id=change['rule'],basis='GENERATED_DESIGN_DELIVERY_PROJECTION')
        e['code']=aliases.get(old_code,old_code)
    for layer,rows in result['layers'].items():
        codes=[r['properties']['CODE'] for r in rows]
        if len(codes)!=len(set(codes)):raise ValueError('STRICT_LAYER_DUPLICATE_CODE:'+layer)
        for row in rows:
            if set(row['properties'])!=set(schema[layer]):raise ValueError('STRICT_LAYER_FIELDS:'+layer)
            for field,value in row['properties'].items():
                if isinstance(value,str) and len(value.encode('utf8'))>schema[layer][field]['width']:raise ValueError('STRICT_WIDTH:'+layer+'.'+field)
                if value is not None and schema[layer][field]['type']=='Integer' and type(value) is not int:raise ValueError('STRICT_INTEGER_TYPE:'+layer+'.'+field)
    return result,dict(official_names_types_widths_retained=True,field_counts={k:len(v) for k,v in schema.items()},geometry_and_immutable_identity_preserved=True,source_files_overwritten=False,code_aliases=alias_rows,field_changes=changes,full_source_values_retained=True)


def run(source,output):
    output.mkdir(exist_ok=False);baseline=json.loads((source/'source-baseline.json').read_text(encoding='utf8'));model=json.loads((source/'completion-result.json').read_text(encoding='utf8'))
    for path,expected in model['source_pins'].items():
        if hashlib.sha256(Path(path).read_bytes()).hexdigest()!=expected:raise ValueError('SOURCE_PIN_CHANGED')
    for name in ['source-baseline.json','completion-result.json','before-after-completion.png']:
        shutil.copy2(source/name,output/name)
    summary=[]
    for mode in ['LENGTH','COST']:
        old=json.loads((source/(mode+'-records')/'design-records.json').read_text(encoding='utf8'));new,audit=strict_projection(old);target=output/(mode+'-records');target.mkdir()
        for name,value in [('design-records.json',new),('strict-field-audit.json',audit),('audit.json',dict(quality=new['quality'],pending=new['pending'],strict_projection=audit['official_names_types_widths_retained']))]:
            (target/name).write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf8')
        (target/'original-candidate-records.json').write_text(json.dumps(old,ensure_ascii=False,indent=2),encoding='utf8')
        codes={k:{r['properties']['CODE'] for r in rows} for k,rows in new['layers'].items()}
        for row in new['layers']['CABLE']:
            for field in ['ORIGINE','EXTREMITE']:
                if row['properties'][field] not in codes['SITE']|codes['BOITE']|codes['IMB']:raise ValueError('STRICT_OPTICAL_REFERENCE:'+field)
        for row in new['layers']['BOITE']:
            if row['properties']['CABLE_AMONT'] not in codes['CABLE']:raise ValueError('STRICT_UPSTREAM_REFERENCE')
        for row in new['layers']['IMB']:
            if row['properties']['BPE_CODE'] not in codes['BOITE']:raise ValueError('STRICT_PREMISE_REFERENCE')
        summary.append(dict(mode=mode,counts={k:len(v) for k,v in new['layers'].items()},shortened_codes=len(audit['code_aliases']),field_projections=len(audit['field_changes']),all_references_resolve=True,official_schema_widths=True))
    (output/'strict-verification.json').write_text(json.dumps(dict(status='PASS',cases=summary,services=dict(Counter(r['status'] for r in model['services'])),source_pins_unchanged=True),ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps(dict(status='PASS',cases=summary),ensure_ascii=True),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--source',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args();run(a.source,a.output)
