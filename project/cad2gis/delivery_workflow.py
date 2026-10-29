"""Portable evidence-led handover, shared by application, Web and batch runs."""
from collections import defaultdict
from pathlib import Path
import html
import json
import hashlib
import sqlite3


def _business_source_matches(root):
    matches=defaultdict(list)
    for gpkg in (root/'gpkg').glob('*.gpkg'):
        with sqlite3.connect(gpkg) as conn:
            tables={r[0] for r in conn.execute("select name from sqlite_master where type='table'")}
            for layer in ('SITE','BOITE','PTECH','IMB','CABLE','INFRASTRUCTURE','ZPM','ZNRO'):
                if layer not in tables:continue
                cols={r[1] for r in conn.execute(f'PRAGMA table_info("{layer}")')}
                fields=[f for f in ('HANDLE','SOURCE_HANDLE') if f in cols]
                if not fields:continue
                for row in conn.execute('SELECT '+','.join('"'+f+'"' for f in fields)+f' FROM "{layer}"'):
                    for source in set(str(v) for v in row if v):
                        matches[source].append(dict(layer=layer,feature_handle=str(row[0])))
    return matches


def _nested_insert_svg(doc, handle):
    from ezdxf.addons.drawing import Frontend, RenderContext, config, svg, layout
    backend=svg.SVGBackend()
    cfg=config.Configuration(background_policy=config.BackgroundPolicy.WHITE,
        image_policy=config.ImagePolicy.IGNORE,proxy_graphic_policy=config.ProxyGraphicPolicy.IGNORE)
    Frontend(RenderContext(doc),backend,config=cfg).draw_entities([doc.entitydb[handle]])
    return backend.get_string(layout.Page(100,100))

STYLE = '''body{font:16px/1.6 system-ui,"Microsoft YaHei";color:#251e36;background:#faf9fc;margin:0;padding:28px 5vw}main{max-width:1160px;margin:auto}a{color:#613cb0}h1{font-size:30px}h2{font-size:21px;margin-top:34px}table{border-collapse:collapse;width:100%;background:white}td,th{padding:12px;text-align:left;vertical-align:top;border-bottom:1px solid #ded9e5}code{overflow-wrap:anywhere}small{color:#685f76}img{max-width:240px;height:150px;object-fit:contain}nav{display:flex;gap:20px;flex-wrap:wrap}pre{white-space:pre-wrap} @media(max-width:600px){body{padding:14px}td,th{padding:7px;font-size:13px}}'''


def save(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf8')


def _symbol_svg(records):
    """Render measured block-definition geometry, not invented business icons."""
    shapes, bounds = [], []
    for record in records:
        geometry = record.get('geometry') or {}
        if geometry.get('type') not in ('LineString', 'Polygon'):
            continue
        coords = geometry['coordinates'][0] if geometry['type'] == 'Polygon' else geometry['coordinates']
        if not coords:
            continue
        points = [(float(p[0]), -float(p[1])) for p in coords]
        bounds.extend(points)
        shapes.append('<polyline points="' + ' '.join(f'{x:.9g},{y:.9g}' for x,y in points) + '"/>')
    if not bounds:
        return None
    x0=min(p[0] for p in bounds);y0=min(p[1] for p in bounds)
    width=max(p[0] for p in bounds)-x0;height=max(p[1] for p in bounds)-y0
    pad=max(width,height,1)*.08
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{x0-pad} {y0-pad} {width+2*pad} {height+2*pad}"><g fill="none" stroke="#493174" stroke-width="{pad/10}">' + ''.join(shapes) + '</g></svg>'


def write_symbol_catalog(root, index, limit=64):
    root=Path(root);folder=root/'audit/symbols';folder.mkdir(parents=True,exist_ok=True)
    by_owner=defaultdict(list);blocks={};counts=defaultdict(int);instances=defaultdict(list)
    business=_business_source_matches(root);doc=None
    for record in index['records']:
        if record.get('insert_chain'):
            by_owner[(record['layout'],record['insert_chain'][0])].append(record)
        elif record['type']=='INSERT':
            name=record.get('block_name','');counts[name]+=1;blocks.setdefault(name,record);instances[name].append(record['handle'])
    entries=[];rows=[]
    for number,(name,instance) in enumerate(sorted(blocks.items())):
        if number>=limit:break
        children=by_owner[(instance['layout'],instance['handle'])]
        direct=[r for r in children if len(r.get('insert_chain',[]))==1 and r['type']!='INSERT']
        svg=_symbol_svg(direct)
        nested=sum(len(r.get('insert_chain',[]))>1 for r in children)
        method='DIRECT_DEFINITION_GEOMETRY'
        if nested:
            try:
                if doc is None:
                    import ezdxf
                    doc=ezdxf.readfile(root/'audit/source_evidence/source.dxf')
                svg=_nested_insert_svg(doc,instance['handle'])
                method='EZDXF_INSERT_WITH_NESTED_TRANSFORMS'
                nested=0
            except Exception:
                method='DIRECT_GEOMETRY_NESTED_REVIEW_REQUIRED'
        filename=f'block-{number+1:03}.svg' if svg else None
        if svg:(folder/filename).write_text(svg,encoding='utf8')
        entry=dict(block=name,source_handle=instance['handle'],layout=instance['layout'],instances=counts[name],
                   file=filename,status='GEOMETRY_PREVIEW_ONLY' if svg else 'NATIVE_REVIEW_REQUIRED',
                   nested_children_omitted=nested,render_method=method,
                   svg_sha256=hashlib.sha256((folder/filename).read_bytes()).hexdigest() if svg else None,
                   business_matches=[dict(source_handle=h,**item) for h in instances[name] for item in business.get(h,[])],
                   semantic_mapping='ENGINE_MAPPING_REQUIRES_REVIEW',source_sha256=index['source_sha256'])
        entries.append(entry)
        picture=f'<a href="{filename}"><img src="{filename}" alt="{html.escape(name,quote=True)}"></a>' if svg else '请查看原图'
        classes=', '.join(sorted({x['layer'] for x in entry['business_matches']})) or '未进入正式业务层'
        rows.append(f'<tr><td>{picture}</td><td>{html.escape(name)}<br><small>HANDLE {instance["handle"]} · {counts[name]} 次</small></td><td>{html.escape(classes)}<br>{entry["status"]}<br>转换分类待人工复核；嵌套几何省略 {entry["nested_children_omitted"]} 项</td></tr>')
    payload=dict(schema_version='fiberweave-symbol-catalog-1',source_sha256=index['source_sha256'],entries=entries,
                 distinct_blocks=len(blocks),omitted_blocks=max(0,len(blocks)-limit),
                 limitations='Measured source vectors. Nested INSERTs use the recorded transforms when render_method confirms it. Fonts, proxy and external references require original CAD review. Business matches are actual output lineage, not human-approved symbol semantics; QGIS uses standardized markers.')
    save(folder/'catalog.json',payload)
    (folder/'index.html').write_text(f'<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>来源符号 · FiberWeave</title><style>{STYLE}</style><main><a href="../../workflow.html">交付流程</a><h1>来源符号与 SVG 样本</h1><p>由绑定原图的块几何导出，嵌套变换的渲染方式见 catalog.json。字体、代理对象、外部参照仍需原件检查。下方分类来自实际转换结果，尚待人工确认；QGIS 使用标准业务符号。共 {len(blocks)} 类，展示前 {len(entries)} 类。</p><table><tr><th>几何预览</th><th>来源</th><th>复核状态</th></tr>{"".join(rows)}</table></main>',encoding='utf8')
    return payload


def _write_review_launcher(root,source_hash):
    page='''<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>交互审阅入口</title><style>STYLE</style><main><h1>源图、业务与配准复核</h1><p>交互工作台提供完整源实例检索、双向对象定位、控制点保存、检查点残差和独立 QGIS 交付版本。当前原件 SHA256：<code>SOURCE_HASH</code>。</p><p>启动 FiberWeave 本地服务后打开。文件随交付搬移时，原图和证据仍可离线阅读；保存审阅需要连接服务中登记的对应交付。</p><label>工作台地址 <input id="address" style="width:80%" aria-label="工作台地址"></label><p><button id="open">核对原件并打开工作台</button></p><p id="status" role="status"></p><a href="../workflow.html">返回交付流程</a></main><script>
const expected='SOURCE_HASH',address=document.getElementById('address'),status=document.getElementById('status');
const route=location.pathname.match(/(\\/delivery-review\\/(?:job|corpus|version|package)\\/[^/]+)\\/files\\//),job=location.pathname.match(/(?:\\/api)?\\/files\\/([^/]+)\\//),corpus=location.pathname.match(/\\/deliveries\\/([^/]+)\\//);
address.value=route?location.origin+(location.pathname.startsWith('/api/')?'/api':'')+route[1]+'/ui':job?location.origin+(location.pathname.startsWith('/api/')?'/api':'')+'/delivery-review/job/'+job[1]+'/ui':corpus?'http://127.0.0.1:8001/delivery-review/corpus/'+corpus[1]+'/ui':'';
document.getElementById('open').onclick=()=>{try{const u=new URL(address.value);if(!['http:','https:'].includes(u.protocol)||!u.pathname.endsWith('/ui'))throw Error('请填写服务中的交互工作台地址');u.searchParams.set('expected_source',expected);location.href=u.href}catch(e){status.textContent=e.message}};
</script>'''.replace('STYLE',STYLE).replace('SOURCE_HASH',source_hash)
    (root/'audit/review-workspace.html').write_text(page,encoding='utf8')


def write_workflow(root, manifest, *, stats=None, source_index=None):
    has_conversion_stats=stats is not None
    root=Path(root);stats=stats or {}
    source_hash=str(manifest['source'].get('sha256') or '').lower()
    evidence=root/'audit/source_evidence'
    if source_index is None and (evidence/'source_index.json').exists():
        from .source_replay import load_bundle
        source_index=load_bundle(evidence,source_hash)
    if source_index and not (root/'audit/symbols/catalog.json').exists():write_symbol_catalog(root,source_index)
    binding_path=root/'audit/review-workspace/binding.json'
    if source_index and (evidence/'source_index.json').is_file():
        if binding_path.exists():
            binding=json.loads(binding_path.read_text(encoding='utf8'))
            if binding.get('source_sha256')!=source_hash or binding.get('source_index_sha256')!=hashlib.sha256((evidence/'source_index.json').read_bytes()).hexdigest():
                raise ValueError('Review workspace binding differs from the current source evidence')
            # Packaging a derived project must retain the exact registration.
        elif has_conversion_stats:
            save(binding_path,dict(schema_version='fiberweave-review-binding-1',source_sha256=source_hash,
                 source_index_sha256=hashlib.sha256((evidence/'source_index.json').read_bytes()).hexdigest(),
                 crs=manifest.get('crs',{}),geodata_transform=stats.get('geodata_transform') or {'applied':False},
                 coordinate_evidence=(stats.get('crs_detection') or {}).get('coordinate_evidence', {}),
                 coordinate_note=(stats.get('crs_detection') or {}).get('note', '')))
        if binding_path.exists():
            _write_review_launcher(root,source_hash)
    stage_evidence={key:stats.get(key) for key in ('entity_inventory','crs_detection','geodata_transform','source_audit','preprocess_timings_seconds','legend','object_assembly','spatial_partition','profile_resolution','context_inference','multi_root_cable_assembly','telecom_delivery','strategy_plan','fdt_site_mapping','fdt_site_connections','validation_items','review_queue') if key in stats}
    for key in ('source_reference_registration', 'service_zone_delivery', 'telecom_callouts', 'source_area_context', 'stage_timings_seconds', 'crs_resolution', 'source_symbol_contacts', 'reference_grid_location'):
        if key in stats:
            stage_evidence[key] = stats[key]
    if stats.get('source_area_context', {}).get('status') == 'AREA_IDENTIFIED':
        save(root/'audit/source-area.json', stats['source_area_context'])
        place = stats['source_area_context']['matches'][0]
        geometry = place.get('geometry_wgs84') or {'type':'Point','coordinates':place['center_wgs84']}
        save(root/'audit/location-context.geojson', {'type':'FeatureCollection','features':[
            {'type':'Feature','geometry':geometry,'properties':{
                'name':place['name'],'scope':stats['source_area_context']['scope'],
                'source_sha256':source_hash,'asset_transform_applied':False,
                'source_epsg_inferred':False,'map_url':place.get('map_url',''),
                'evidence_json':json.dumps(place['source_evidence'],ensure_ascii=False)}}]})
    if stats.get('reference_grid_location', {}).get('candidates'):
        save(root/'audit/reference-grid-location.json',stats['reference_grid_location'])
    if stats.get('source_area_context', {}).get('status') == 'AREA_IDENTIFIED':
        from .location_delivery import write_location_maps
        write_location_maps(root,stats,source_hash)
    if stage_evidence:save(root/'audit/stages.json',dict(source_sha256=source_hash,stages=stage_evidence))
    candidates={
        'source': [('source_index','audit/source_evidence/source_index.json'),('source_viewer','audit/source_evidence/index.html'),('normalized_dxf','audit/source_evidence/source.dxf')],
        'evidence': [('partition_evidence','audit/partition_evidence.json'),('asset_naming','audit/asset_naming.json'),('source_accounting','audit/source_cad/source-accounting.json'),('stage_evidence','audit/stages.json'),('map_review','audit/review.html'),('dimensions','audit/source_evidence/dimensions.json'),('lengths','audit/source_evidence/lengths.json')],
        'registration': [('street_location_project','Location.qgz'),('street_context','audit/location-context.geojson'),('source_grid_location','audit/reference-grid-location.json'),('source_area','audit/source-area.json'),('interactive_workspace','audit/review-workspace.html'),('review_binding','audit/review-workspace/binding.json'),('registration_review','audit/source_evidence/calibration.json'),('control_template','audit/source_evidence/control-points-template.csv')],
        'symbols': [('svg_catalog','audit/symbols/index.html'),('symbol_provenance','audit/symbols/catalog.json')],
        'qgis': [('qgis_project','FiberWeave.qgz'),('source_cad_project','SourceCAD.qgz'),('source_cad_geopackage','audit/source_cad/source-cad.gpkg'),('qgis_validation','qgis-validation.json')],
    }
    if source_index and source_index.get('original_file'):
        candidates['source'].insert(0,('original_cad','audit/source_evidence/'+source_index['original_file']))
    if evidence.exists():
        template=evidence/'control-points-template.csv'
        if not template.exists():template.write_text('id,role,source_sha256,source_x,source_y,target_x,target_y,reference_kind,evidence\n',encoding='utf8')
    for number,path in enumerate(sorted(root.rglob('*.gpkg'))):
        relative=path.relative_to(root)
        key='geopackage' if relative.parts[0]=='gpkg' else 'review_geopackage' if relative.parts[0]=='review' else f'auxiliary_geopackage_{number}'
        candidates['qgis'].append((key,relative.as_posix()))
    titles={'source':'1 · 接入与原件绑定','evidence':'2 · 几何、语义和字段证据','registration':'3 · 配准与独立检查点','symbols':'4 · 来源符号与 SVG','qgis':'5 · QGIS 交付与重新加载'}
    calibration={}
    if (evidence/'calibration.json').exists():calibration=json.loads((evidence/'calibration.json').read_text(encoding='utf8'))
    stages=[];named={};rows=[]
    for key,links in candidates.items():
        available=[{'key':name,'path':path} for name,path in links if (root/path).is_file()]
        named.update({x['key']:x['path'] for x in available})
        status=('BOUND' if source_index else 'MISSING') if key=='source' else 'AVAILABLE' if available else 'NOT_BUILT'
        if key=='registration':status=calibration.get('status','PENDING_CONTROL_POINTS')
        if key=='symbols':status='CANDIDATES_REQUIRE_REVIEW' if available else 'NO_SYMBOL_EVIDENCE'
        if key=='qgis':
            validation=root/'qgis-validation.json'
            passed=json.loads(validation.read_text(encoding='utf8')).get('passed') if validation.exists() else None
            status='PACKAGE_BUILT_REVIEW_PENDING' if passed is True else 'PACKAGE_VALIDATION_FAILED' if validation.exists() else 'GPKG_ONLY_QGIS_NOT_BUILT'
        stages.append(dict(id=key,title=titles[key],status=status,artifacts=available))
        links_html='<br>'.join(f'<a href="{html.escape(x["path"],quote=True)}">{html.escape(x["key"])}</a>' for x in available) or '尚未生成'
        rows.append(f'<tr><td>{titles[key]}</td><td>{status}</td><td>{links_html}</td></tr>')
    if (root/'audit/stages.json').exists():named['stage_evidence']='audit/stages.json'
    payload=dict(schema_version='fiberweave-workflow-1',source_sha256=source_hash,stages=stages,artifacts=named,
                 engineering_approval=False,publication_status=manifest.get('publication_status','STAGING'))
    save(root/'workflow.json',payload)
    counts=' · '.join(f'{k}: {v}' for k,v in manifest.get('layer_counts',{}).items())
    page=f'''<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>交付复核 · FiberWeave</title><style>{STYLE}</style><main><h1>{html.escape(manifest['source']['name'])}</h1><p>原件 → 分阶段证据 → 配准复核 → 来源符号 → QGIS 交付</p><p><code>SHA256 {source_hash}</code></p><p>{counts}</p><table><tr><th>阶段</th><th>实际状态</th><th>打开证据</th></tr>{''.join(rows)}</table><h2>使用顺序</h2><ol><li>先核对绑定的 original 原件与 source.dxf；在证据查看器输入 HANDLE 定位。DXF 回放有字体及外参限制，不等同于原生 CAD 截图。</li><li>查看阶段证据、地图复核、字段及长度来源。空图层表示没有形成正式要素，不能据此认定原图不存在设施。</li><li>使用测量成果填写控制点模板，分开 control 和 check。至少三个不共线控制点及两个独立检查点；打开 interactive_workspace，保存点表、拟合并检查残差；预览确认后生成独立 QGIS 版本。离线也可运行 review_registration.py。底图点击只提供相对参照，没有实测检查点不能认定定位精度。</li><li>SVG 目录仅供符号含义复核；没有明确图例证据的块不自动贴上业务标签。</li><li>打开 FiberWeave.qgz，保持同目录 GPKG、Shape、audit。查看 qgis-validation.json 的重新加载与搬移检查结果。几何可打开不等于工程批准。</li></ol><nav><a href="conversion_manifest.json">转换清单</a><a href="workflow.json">流程清单</a><a href="audit/stages.json">分阶段证据</a></nav><p><b>待人工复核。</b> 自动检查、几何保真、业务含义与实测定位是不同结论。本包不自动发布。</p></main>'''
    (root/'workflow.html').write_text(page,encoding='utf8')
    return payload
