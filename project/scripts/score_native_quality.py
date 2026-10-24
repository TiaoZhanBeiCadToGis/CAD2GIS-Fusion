"""Score native outputs against frozen source evidence, without restyling."""
import sys,json,csv,re,math
from pathlib import Path
from collections import defaultdict,Counter
from shapely.geometry import Point,LineString
from shapely.ops import unary_union
from shapely.affinity import affine_transform
from conversion_benchmark_data import read_output,local_grid_matrix
import conversion_benchmark_data as data
ROOT=Path(__file__).resolve().parents[2]
OLD=ROOT/'project/data/temp/conversion-benchmark-20261023'
OUT=ROOT/'outputs/conversion-quality-20261023'
sys.path.append(str(ROOT/'project/data/temp/remaining-review-20261023/bundled-shipped/tracenet_cad2gis/engine/vendor'))
import ezdxf
from ezdxf.path import make_path

def paths(method,sample):
    folder=OUT/'runs'/('sky-oda' if method=='sky' else method)/sample
    return list((folder/'gpkg').glob('*.gpkg')) if method=='fiberweave' else list(folder.glob('*.gpkg'))
data.paths_for=paths
def line(e):
    try:return LineString([tuple(v)[:2] for v in make_path(e).flattening(.005)])
    except Exception:return None
def norm(s):return re.sub(r'\s+',' ',str(s or '')).strip()
def main():
    cases=json.loads((OLD/'evaluation-cases.json').read_text(encoding='utf8'))['cases']
    projects=json.loads((OUT/'native-projects.json').read_text(encoding='utf8'))
    results=[];decisions=[]
    for sample in ['Indonesia','Morocco']:
        doc=ezdxf.readfile(OLD/'sources'/f'{sample}.dxf')
        texts=[e for e in doc.modelspace() if e.dxftype() in ['TEXT','MTEXT']]
        scases=[c for c in cases if c['sample']==sample]
        for method in ['sky','zero2','studio','mola','fiberweave']:
            records,layers=read_output(method,sample)
            if not records:
                results.append(dict(method=method,sample=sample,status='NO_BUSINESS_DELIVERY'));continue
            project=next(x for x in projects if x['method']==method and x['sample']==sample)
            visible={x['source'].split('|layername=')[-1] for x in project['layers'] if x['visible']}
            by_h=defaultdict(list)
            for r in records:
                for h in r['handles']:by_h[h].append(r)
            # Sky has no source HANDLE. Match only exact insertion XY plus
            # original layer/block, or entire source line to within 1 cm.
            # No nearest-neighbour object guesses and no output mutations.
            if method=='sky':
                for c in scases:
                    e=doc.entitydb[c['handle']]
                    if e.dxftype()=='INSERT':
                        x,y=tuple(e.dxf.insert)[:2]
                        matches=[r for r in records if r['props'].get('src_layer')==e.dxf.layer and r['props'].get('block_name')==e.dxf.name and r['props'].get('blk_ins_x') is not None and math.hypot(r['props']['blk_ins_x']-x,r['props']['blk_ins_y']-y)<.0001]
                    else:
                        g=line(e);matches=[]
                        if g is not None:
                            matches=[r for r in records if r['cad_layer']==e.dxf.layer and r['geometry'] is not None and r['geometry'].geom_type in ['LineString','MultiLineString'] and g.hausdorff_distance(r['geometry'])<.01]
                    by_h[c['handle']]=matches
            negative=[];positive=[];semantic=[]
            for c in scases:
                rs=by_h[c['handle']];shown=[r for r in rs if r['table'] in visible]
                roles={r['role'] for r in rs if r['role']}
                neg=c['expected']=='EXCLUDE_PHYSICAL'
                ok=(not roles) if neg else c['expected'] in roles and not(c['expected']=='INFRASTRUCTURE' and 'CABLE' in roles)
                if neg:negative.append(not shown)
                else:positive.append(bool(rs))
                if method in ['mola','fiberweave']:semantic.append(ok)
                decisions.append(dict(sample=sample,method=method,handle=c['handle'],expected=c['expected'],source_preserved=bool(rs),present_in_visible_layers=bool(shown),roles=sorted(roles),business_class_correct=ok if semantic or method in ['mola','fiberweave'] else None,match_rule='source HANDLE' if method!='sky' else 'source insertion+layer+block or complete line Hausdorff <1 cm',references=c['references']))
            # Retention of text is separate from whether labels are turned on.
            exact_texts={norm(r['text']) for r in records if r['text']}
            text_occurrences=sum(norm(e.plain_text()) in exact_texts for e in texts)
            row=dict(sample=sample,method=method,status='SUCCESS',physical_source_preserved=sum(positive),physical_source_total=len(positive),nonphysical_removed=sum(negative),nonphysical_total=len(negative),manual_semantic_correct=sum(semantic) if semantic else None,manual_semantic_total=len(semantic) if semantic else None,text_content_found=text_occurrences,text_content_total=len(texts),text_metric='source text string found somewhere in output; duplicates not identity recall',detail_visible_labels=len(project['visible_labels']),native_labeling_enabled=any(l['labels'] and l['visible'] for l in project['layers']))
            row['nonphysical_confirmed_present']=len(negative)-sum(negative)
            if sample=='Indonesia':
                x0,y0,x1,y1=project['extent']
                expected_ids=sorted({e.plain_text() for e in texts if e.dxf.layer=='FAT' and e.plain_text().startswith('DMPH-') and x0<=e.dxf.insert.x<=x1 and y0<=e.dxf.insert.y<=y1})
                label_texts={norm(x['text']) for x in project['visible_labels']}
                row['detail_source_box_ids']=expected_ids
                row['detail_readable_box_ids']=[s for s in expected_ids if norm(s) in label_texts]
            if sample=='Morocco':
                expected=affine_transform(Point(tuple(doc.entitydb['100704CF'].dxf.insert)[:2]),local_grid_matrix(sample))
                geoms=[r['world_geometry'] for r in by_h['100704CF'] if r['world_geometry'] is not None]
                row['geodata_anchor_error_m']=expected.distance(unary_union(geoms)) if geoms else None
                row['geodata_anchor_expected_xy']=[expected.x,expected.y]
            if method in ['fiberweave','mola']:
                roles=defaultdict(list)
                for r in records:roles[r['role']].append(r)
                boxcodes={r['props'].get('CODE') for r in roles['BOITE']}-{None,''}
                nodes=boxcodes|({r['props'].get('CODE') for r in roles['SITE']}-{None,''})
                homes=roles['IMB'];cables=roles['CABLE']
                row.update(home_box_link_valid=sum(r['props'].get('BPE_CODE') in boxcodes for r in homes),home_box_link_total=len(homes),cable_end_links_valid=sum(r['props'].get('ORIGINE') in nodes and r['props'].get('EXTREMITE') in nodes for r in cables),cable_end_links_total=len(cables),sling_wrongly_optical=sum(r['cad_layer'].upper()=='SLING WIRE' for r in cables))
            results.append(row);print(json.dumps(row,ensure_ascii=False),flush=True)
    (OUT/'quality-metrics.json').write_text(json.dumps(dict(protocol='native-quality-v2',results=results,scope='same two development drawings; frozen manual cases; native layer styles; no cross-task total score'),ensure_ascii=False,indent=2),encoding='utf8')
    (OUT/'quality-decisions.json').write_text(json.dumps(decisions,ensure_ascii=False,indent=2),encoding='utf8')
    with (OUT/'quality-metrics.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(dict.fromkeys(k for r in results for k in r)));w.writeheader();w.writerows(results)
if __name__=='__main__':main()
