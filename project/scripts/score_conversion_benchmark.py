"""Reproducible, source-keyed scoring. Never treats feature count as accuracy.

Run with QGIS Python. Inputs and upstream outputs are read only. Manual labels
are retrospective development samples, not an independent held-out benchmark.
"""
from pathlib import Path
import sys,json,re,csv,math,hashlib
from collections import Counter,defaultdict
from conversion_benchmark_data import BENCH,PROJECT,METHODS,read_output,dump,native_text,local_grid_matrix
sys.path.append(str(Path.home()/'AppData/Roaming/QGIS/QGIS3/profiles/default/python/plugins/fiberweave/engine/vendor'))
import ezdxf
import numpy as np
from shapely.geometry import LineString,Point
from shapely.ops import unary_union
from shapely.affinity import affine_transform
from pyproj import Transformer

OUT=PROJECT.parent/'outputs/conversion-benchmark-20261023'

def truth_cases(docs):
    cases={};excluded=[]
    for book in json.loads((BENCH/'manual-ground-truth-frozen.json').read_text(encoding='utf-8')):
        sample='Indonesia' if '印尼' in book['file'] else 'Morocco'
        for sheet,rows in book['sheets'].items():
            if sheet not in ['业务对象','待复核候选'] and '校对4.0.1' not in sheet:continue
            for row in rows:
                h=str(row.get('HANDLE','')).upper(); note=str(row.get('NOTE') or '')
                typ=str(row.get('CORRECT_TYPE') or row.get('FEATURE_TYPE') or '')
                layer=str(row.get('LAYER') or '')
                ref=dict(file=Path(book['file']).name,sha256=book['sha256'],sheet=sheet,row=row['excel_row'],original=row)
                if not re.fullmatch('[0-9A-F]+',h) or h not in docs[sample].entitydb:
                    excluded.append(dict(sample=sample,handle=h,reason='非原始实体 HANDLE 或在冻结 DXF 中不存在',reference=ref));continue
                if '图例' in note or '原理区' in note or '原理图区' in note or typ=='功能连接':expected='EXCLUDE_PHYSICAL'
                elif 'SLING' in layer.upper():expected='INFRASTRUCTURE'
                elif 'POLE' in layer.upper():expected='PTECH'
                elif 'FDT' in layer.upper() and typ=='箱体':expected='SITE'
                elif typ=='箱体':expected='BOITE'
                elif typ=='光缆':expected='CABLE'
                else:
                    excluded.append(dict(sample=sample,handle=h,reason='标注不能唯一映射到本次评价类别',reference=ref));continue
                key=(sample,h)
                if key in cases:
                    if cases[key]['expected']!=expected:raise ValueError(f'Conflicting truth {key}')
                    cases[key]['references'].append(ref)
                else:cases[key]=dict(sample=sample,handle=h,expected=expected,note=note,source_layer=layer,references=[ref])
    return list(cases.values()),excluded

def source_line(e):
    if e.dxftype()=='LWPOLYLINE':
        if any(abs(p[4])>1e-12 for p in e.get_points()):raise ValueError('Curved path requires explicit sampling')
        pts=[tuple(p[:2]) for p in e.get_points()]
        if e.closed:pts.append(pts[0])
        return LineString(pts)
    if e.dxftype()=='LINE':return LineString([tuple(e.dxf.start)[:2],tuple(e.dxf.end)[:2]])
    raise ValueError(e.dxftype())

def normalized_text(t):return re.sub(r'\s+',' ',native_text(t)).strip()

def numerical_calibration():
    sys.path.insert(0,str(PROJECT))
    from cad2gis.control_points import fit_control_points,calibrate_geometries
    runs=[]
    for method in ['similarity','affine']:
        for seed in range(20):
            rng=np.random.default_rng(seed)
            src=np.vstack([[[0,0],[1000,0],[1000,1000],[0,1000]],rng.uniform(20,980,(30,2))])+[13683000,68000]
            theta=rng.uniform(-math.pi,math.pi);scale=rng.uniform(.5,2)
            A=scale*np.array([[math.cos(theta),-math.sin(theta)],[math.sin(theta),math.cos(theta)]])
            if method=='affine':A=A@np.array([[1,.14],[.05,1.1]])
            dst=(src-src[0])@A.T+[500000,9300000]
            points=[dict(id=f'p{i}',source_x=x,source_y=y,target_x=X,target_y=Y,role='control' if i<4 else 'check',evidence=f'SYNTHETIC seed={seed}; known matrix') for i,((x,y),(X,Y)) in enumerate(zip(src,dst))]
            fit=fit_control_points(points,source_crs='LOCAL',target_crs='EPSG:32751',tolerance_m=.001,method=method)
            preview=calibrate_geometries([Point(*src[4])],fit)
            runs.append(dict(method=method,seed=seed,controls=4,independent_checks=30,status=fit['status'],rmse_m=fit['check_statistics']['rmse_m'],max_m=fit['check_statistics']['max_m'],preview_error_m=preview[0].distance(Point(*dst[4]))))
    # Boundary tests intentionally corrupt independent checks, not fitted controls.
    guards=[]
    for name,change in [('check_outlier',lambda p:p[-1].update(target_x=p[-1]['target_x']+3)),('outside_hull',lambda p:p[-1].update(source_x=p[-1]['source_x']+5000)),('missing_checks',lambda p:p.__delitem__(slice(4,None)))]:
        p=json.loads(json.dumps(points));change(p)
        fit=fit_control_points(p,source_crs='LOCAL',target_crs='EPSG:32751',tolerance_m=.001,method='affine')
        guards.append(dict(case=name,status=fit['status'],correctly_withheld=fit['status']!='VALIDATED_AT_CHECK_POINTS'))
    return dict(label='数值仿真；已知变换，控制点与检查点分离；不代表实地绝对定位',runs=runs,guards=guards)

def main():
    OUT.mkdir(parents=True,exist_ok=True)
    docs={s:ezdxf.readfile(BENCH/'sources'/f'{s}.dxf') for s in ['Indonesia','Morocco']}
    cases,excluded=truth_cases(docs)
    dump(BENCH/'evaluation-cases.json',dict(cases=cases,excluded=excluded,crosswalk='FDT->SITE; box->BOITE; pole->PTECH support; Sling->INFRASTRUCTURE; legend/schematic->exclude physical',scope='Retrospective development sample'))
    results=[];decisions=[];geometry=[];contracts=[];dimensions={};inventory=[];georeferencing=[]
    for sample,doc in docs.items():
        src_texts={e.dxf.handle:normalized_text(e.plain_text()) for e in doc.modelspace() if e.dxftype() in ['TEXT','MTEXT']}
        src_blocks={e.dxf.handle for e in doc.modelspace() if e.dxftype()=='INSERT'}
        positives=[c for c in cases if c['sample']==sample and c['expected']!='EXCLUDE_PHYSICAL']
        negatives=[c for c in cases if c['sample']==sample and c['expected']=='EXCLUDE_PHYSICAL']
        for method in METHODS:
            records,layers=read_output(method,sample)
            if not records:
                results.append(dict(method=method,sample=sample,status='NO_BUSINESS_DELIVERY',features=None));continue
            by_h=defaultdict(list)
            for r in records:
                for h in r['handles']:by_h[h].append(r)
            handles=set(by_h)
            if sample=='Morocco':
                # A common manually labeled physical box, not a fitted control point.
                # Compare each method's declared-CRS output BEFORE display alignment.
                anchor_handle='100704CF';ent=doc.entitydb[anchor_handle]
                expected=affine_transform(Point(tuple(ent.dxf.insert)[:2]),local_grid_matrix(sample))
                geometries=[r['world_geometry'] for r in by_h[anchor_handle] if r.get('world_geometry') is not None]
                actual_distance=expected.distance(unary_union(geometries)) if geometries else None
                georeferencing.append(dict(method=method,sample=sample,handle=anchor_handle,source_local_xy=list(ent.dxf.insert)[:2],expected_projected_xy=[expected.x,expected.y],raw_output_distance_m=actual_distance,definition='GEODATA 声明位置与原始 GIS 几何的距离；未做展示纠偏；无 HANDLE 时不强行配对'))
            semantic=method in ['mola','fiberweave']
            pos_ok=neg_ok=0
            for c in positives+negatives:
                pred={r['role'] for r in by_h[c['handle']] if r['role']}
                ok=(not pred) if c['expected']=='EXCLUDE_PHYSICAL' else c['expected'] in pred
                # A source represented both as optical cable and support is a false promotion.
                if c['expected']=='INFRASTRUCTURE' and 'CABLE' in pred:ok=False
                if c['expected']=='EXCLUDE_PHYSICAL':neg_ok+=ok
                else:pos_ok+=ok
                decisions.append(dict(method=method,sample=sample,handle=c['handle'],expected=c['expected'],predicted=','.join(sorted(pred)) if semantic else 'RAW_CAD',source_preserved=bool(by_h[c['handle']]),correct=ok if semantic else None,reference='; '.join(f"{x['file']}!{x['sheet']}:{x['row']}" for x in c['references']),note=c['note']))
            txt_ok=sum(any(normalized_text(r['text'])==t for r in by_h[h]) for h,t in src_texts.items())
            row=dict(method=method,sample=sample,status='OK',features=len(records),layers=len(layers),invalid_geometries=sum(not r['geometry'].is_valid for r in records if r['geometry'] is not None),unreadable_geometries=sum(bool(r.get('geometry_error')) for r in records),
                     positive_source_handles=sum(c['handle'] in handles for c in positives),positive_source_total=len(positives),
                     positive_semantic_correct=pos_ok if semantic else None,positive_semantic_total=len(positives) if semantic else None,
                     negative_exclusion_correct=neg_ok if semantic else None,negative_exclusion_total=len(negatives) if semantic else None,
                     model_text_exact=txt_ok,model_text_total=len(src_texts),block_instance_handles=len(src_blocks&handles),block_instance_total=len(src_blocks),
                     business_layer_counts=dict(Counter(r['role'] for r in records if r['role'])))
            results.append(row);inventory.extend(dict(method=method,sample=sample,**l) for l in layers)
            if sample=='Indonesia':
                for h in ['13542','13546','13549','1354C','1354F','13552']:
                    source=source_line(doc.entitydb[h]);lines=[r['geometry'] for r in by_h[h] if r['geometry'] is not None and r['geometry'].geom_type in ['LineString','MultiLineString']]
                    merged=unary_union(lines) if lines else None
                    distance=source.hausdorff_distance(merged) if merged is not None else None
                    geometry.append(dict(method=method,sample=sample,handle=h,source_length_m=source.length,output_union_length_m=merged.length if merged is not None else None,hausdorff_m=distance,within_1cm=distance<=.01 if distance is not None else None))
                if semantic:
                    roles=defaultdict(list)
                    for r in records:roles[r['role']].append(r)
                    box_codes={r['props'].get('CODE') for r in roles['BOITE']}-{None,''}
                    nodes=box_codes|({r['props'].get('CODE') for r in roles['SITE']}-{None,''})
                    imb=roles['IMB'];cables=roles['CABLE'];poles=roles['PTECH']
                    add=lambda metric,n,d,definition:contracts.append(dict(method=method,sample=sample,metric=metric,numerator=n,denominator=d,definition=definition))
                    add('Homepass 对象恢复',len({h for r in imb for h in r['handles'] if h in doc.entitydb and doc.entitydb[h].dxf.layer=='Home Number'}),sum(e.dxf.layer=='Home Number' and e.dxftype() in ['TEXT','MTEXT'] for e in doc.modelspace()),'原图 Home Number 文本 HANDLE 一一恢复；不评价编码命名')
                    add('Homepass 有效箱体关联',sum(r['props'].get('BPE_CODE') in box_codes for r in imb),len(imb),'BPE_CODE 非空且引用本次输出 BOITE.CODE；为关系完整性，非独立人工关联准确率')
                    add('光缆有效光学端点',sum(r['props'].get('ORIGINE') in nodes and r['props'].get('EXTREMITE') in nodes for r in cables),len(cables),'ORIGINE 与 EXTREMITE 均引用 SITE/BOITE；不同方法切段粒度各自为分母')
                    add('业务光缆排除吊线',sum(r['cad_layer'].upper()!='SLING WIRE' for r in cables),len(cables),'CABLE 中不能出现原图 SLING WIRE；分母为各方法输出光缆记录')
                    add('杆件支撑角色明确',sum(str(r['props'].get('TYPE') or '').upper() in ['APPUI','POTEAU','POLE','SUPPORT'] for r in poles),len(poles),'PTECH.TYPE 明确标识支撑物')
                    add('Homepass 业务编码填充',sum(bool(r['props'].get('CODE')) for r in imb),len(imb),'只统计非空，不把填充值视为人工验证正确')
                    hp_errors=[]
                    for r in imb:
                        for h in r['handles']:
                            if h in doc.entitydb and doc.entitydb[h].dxftype()=='TEXT':
                                e=doc.entitydb[h];hp_errors.append(r['geometry'].distance(Point(tuple(e.dxf.insert)[:2])))
                    add('Homepass 锚点误差 ≤ 1 cm',sum(e<=.01 for e in hp_errors),len(hp_errors),'回投源 CRS 后与原图 TEXT 插入点比较；算法坐标保持，不是实测绝对定位')
                    row['homepass_anchor_max_m']=max(hp_errors,default=None)
            print(method,sample,len(records),'manual',pos_ok,'/',len(positives),neg_ok,'/',len(negatives),flush=True)
        # CRS round-trip numerical precision over an actual source grid.
        ps=[tuple(e.dxf.insert)[:2] for e in doc.modelspace() if e.dxftype()=='INSERT']
        epsg=3857 if sample=='Indonesia' else 26192
        fwd=Transformer.from_crs(epsg,4326,always_xy=True);back=Transformer.from_crs(4326,epsg,always_xy=True)
        if sample=='Morocco':ps=[tuple(affine_transform(Point(p),local_grid_matrix(sample)).coords[0]) for p in ps]
        errors=[math.dist(p,back.transform(*fwd.transform(*p))) for p in ps]
        dimensions[sample]=dict(crs_roundtrip_points=len(errors),crs_roundtrip_max_m=max(errors),crs_roundtrip_rmse_m=math.sqrt(sum(e*e for e in errors)/len(errors)))
    dim=json.loads((BENCH/'fiberweave/Indonesia/audit/source_evidence/dimensions.json').read_text())
    rounded=[]
    for d in dim['dimensions']:
        vals=[float(m.group(1)) for t in d.get('rendered_text',[]) if (m:=re.fullmatch(r'\s*(\d+(?:\.\d+)?)\s*m\s*',t))]
        if len(vals)==1 and d.get('geometric_measurement_m') is not None:
            rounded.append(dict(handle=d['handle'],label_m=vals[0],geometry_m=d['geometric_measurement_m'],error_m=abs(vals[0]-d['geometric_measurement_m']),path_status=d['status']))
    dimensions['Indonesia']['dimension_evidence']=dict(total=dim['dimension_count'],status_counts=dim['status_counts'],rounded_integer_labels=rounded,rounding_half_m_pass=sum(r['error_m']<=.5+1e-8 for r in rounded),rounding_max_m=max(r['error_m'] for r in rounded))
    report=dict(protocol='conversion-benchmark-v1',date='2026-10-23',scope='两张历史开发图纸；冻结既有人工校对；通用转换与通信语义分开评分；不做跨任务总分',
                manual_case_counts=dict(Counter(c['sample'] for c in cases)),excluded_label_rows=len(excluded),results=results,contracts=contracts,geometry=geometry,georeferencing=georeferencing,numerical=dimensions,calibration=numerical_calibration())
    dump(OUT/'scores.json',report);dump(OUT/'manual-decisions.json',decisions);dump(BENCH/'output-layers.json',inventory)
    for name,rows in [('method-results',results),('business-contracts',contracts),('manual-decisions',decisions),('geometry-paths',geometry)]:
        fields=list(dict.fromkeys(k for r in rows for k in r))
        with (OUT/f'{name}.csv').open('w',encoding='utf-8-sig',newline='') as f:
            w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(rows)
    print('scores',OUT,flush=True)

if __name__=='__main__':main()
