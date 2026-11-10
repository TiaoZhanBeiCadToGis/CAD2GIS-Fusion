"""Native portable surface/candidate exports, with data-bound integrity receipts."""
from pathlib import Path
from datetime import datetime,timezone
import sys,json,hashlib,time,html,gc,shutil
from copy import deepcopy
from qgis.core import QgsApplication,QgsProject,QgsVectorLayer,QgsRasterLayer,QgsCoordinateReferenceSystem,QgsCoordinateTransform,QgsRectangle,QgsReferencedRectangle,QgsFillSymbol,QgsMarkerSymbol,QgsLineSymbol,Qgis,QgsCategorizedSymbolRenderer,QgsRendererCategory,QgsPalLayerSettings,QgsTextFormat,QgsVectorLayerSimpleLabeling,QgsTextBufferSettings
from qgis.PyQt.QtGui import QColor,QFont
from qgis.PyQt.QtGui import QFontDatabase
from pyproj import Transformer
from shapely.geometry import shape,mapping
from shapely.ops import transform
from shapely.ops import unary_union
def read(p):return json.loads(Path(p).read_text('utf8'))
def dump(p,v):Path(p).parent.mkdir(parents=True,exist_ok=True);Path(p).write_text(json.dumps(v,ensure_ascii=False,indent=2,allow_nan=False),'utf8')
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def vector_file(root,name,rows,crs='EPSG:32629'):
    target=root/'evidence'/(name+'.geojson');target.parent.mkdir(exist_ok=True);tf=Transformer.from_crs(crs,4326,always_xy=True).transform;features=[]
    for i,row in enumerate(rows):
        if not row.get('geometry'):continue
        g=shape(row['geometry'])
        if g.is_empty:continue
        props=row.get('properties',{});props={k:v if isinstance(v,(str,int,float,bool)) or v is None else json.dumps(v,ensure_ascii=False) for k,v in props.items()};props.setdefault('CODE',name+'-'+str(i+1));features.append({'type':'Feature','geometry':mapping(transform(tf,g)),'properties':props})
    dump(target,{'type':'FeatureCollection','features':features});return target
def add_vector(project,path,name,group,color,visible=True,point=False):
    layer=QgsVectorLayer(str(path),name,'ogr')
    if not layer.isValid():raise ValueError('INVALID_EXPORTED_LAYER:'+name)
    if layer.featureCount()==0:return None
    if not any(f.hasGeometry() and not f.geometry().isEmpty() for f in layer.getFeatures()):return None
    if layer.renderer() is None:raise ValueError('UNRENDERABLE_EXPORTED_GEOMETRY:'+name)
    if point:layer.renderer().setSymbol(QgsMarkerSymbol.createSimple({'name':'square','color':color,'outline_color':'white','size':'2'}))
    elif layer.geometryType()==2:layer.renderer().setSymbol(QgsFillSymbol.createSimple({'color':color+',35' if color.count(',')==2 else '0,0,0,0','outline_color':color,'outline_width':'.25'}))
    else:layer.renderer().setSymbol(QgsLineSymbol.createSimple({'line_color':color,'line_width':'.4'}))
    project.addMapLayer(layer,False);group.addLayer(layer).setItemVisibilityChecked(visible);return layer

def style_fixed_asset_roles(layer):
    categories=[]
    for role,label,name,color,size in [('IMB','IMB：楼栋需求点','square','25,30,35','2.5'),('BOITE','PBO：固定箱体','circle','0,185,195','1.7'),('SITE','SITE：固定站点','diamond','175,55,190','2.8')]:
        symbol=QgsMarkerSymbol.createSimple(dict(name=name,color=color,outline_color='white',outline_width='.2',size=size))
        categories.append(QgsRendererCategory(role,symbol,label))
    layer.setRenderer(QgsCategorizedSymbolRenderer('ROLE',categories));layer.setDisplayExpression('"ROLE" || \' \' || "CODE"')
    settings=QgsPalLayerSettings();settings.fieldName='CASE WHEN "ROLE" = \'IMB\' THEN \'IMB \' || right("CODE",4) ELSE \'\' END';settings.isExpression=True
    fmt=QgsTextFormat();fmt.setFont(QFont('Microsoft YaHei',9));fmt.setSize(9);fmt.setColor(QColor('#18242e'));buffer=QgsTextBufferSettings();buffer.setEnabled(True);buffer.setSize(.7);buffer.setColor(QColor('white'));fmt.setBuffer(buffer);settings.setFormat(fmt)
    layer.setLabeling(QgsVectorLayerSimpleLabeling(settings));layer.setLabelsEnabled(True)
def append_context(project,request):
    out=Path(request['output_directory']);prepared=Path(request['prepared_directory']);preview=prepared/'design-surfaces-review-required.json';data=read(preview if preview.is_file() else prepared/'design-surfaces.json');group=project.layerTreeRoot().addGroup('多源研究通行面与待核：非实勘墙脚')
    three=bool(data.get('three_class_review'))
    facts=read(Path(request['fixed_input_directory'])/'original-records.json')
    evidence_group=project.layerTreeRoot().addGroup('边界与历史识别证据：默认隐藏') if three else group
    rows=[('buildings','保守所有权避让包络','235,176,46'),('routing_surface_candidates','研究通行候选面','25,175,150'),('roads','道路研究约束面：路幅待核','105,140,175'),('non_carriageway_access_corridors','通行与街侧候选参考：非车行道边界','80,175,190'),('obstacles_static','其他避让包络','140,90,160')]
    if three:
        buildings=unary_union([shape(f['geometry']) for k in ('buildings','obstacles_static') for f in data['layers'].get(k,[])])
        roads=unary_union([shape(f['geometry']) for k in ('roads','nonmotor_roads_reference') for f in data['layers'].get(k,[])])
        scope=unary_union([shape(f['geometry']) for f in data['layers'].get('design_scope',[])])
        point_transform=Transformer.from_crs(facts['crs'],data['crs'],always_xy=True).transform
        imb_points=[(r.get('properties',r)['CODE'],transform(point_transform,shape(r['geometry']))) for r in facts['layers']['IMB']]
        owned=[]
        for source in data['layers'].get('buildings',[]):
            row=deepcopy(source);props=row.setdefault('properties',{});props['IMB_CODE']=props.get('fixed_owner_reference',{}).get('CODE',props['CODE']);props['IS_PROJECT_BUILDING']=True
            matches=[code for code,point in imb_points if shape(row['geometry']).covers(point)]
            props['IMB_MATCH_COUNT']=len(matches);props['IMB_MATCH_CODES']=';'.join(matches)
            if data.get('surface_admission_status')=='ADMITTED_RESEARCH' and matches!=[props['IMB_CODE']]:raise ValueError('EXPORTED_BUILDING_IMB_SPATIAL_IDENTITY_MISMATCH:'+props['CODE'])
            owned.append(row)
        codes=[row['properties']['IMB_CODE'] for row in owned]
        if len(codes)!=len(set(codes)) or any(not code for code in codes):raise ValueError('EXPORTED_BUILDING_IMB_IDENTITY_NOT_UNIQUE')
        add_vector(project,vector_file(out,'three_class_buildings',owned,data['crs']),'建筑占地面：研究边界',group,'235,176,46')
        other=[]
        for source in data['layers'].get('obstacles_static',[]):
            row=deepcopy(source);row.setdefault('properties',{}).update(IMB_CODE=None,IS_PROJECT_BUILDING=False);other.append(row)
        if other:add_vector(project,vector_file(out,'three_class_other_buildings',other,data['crs']),'其他建筑参考：无项目IMB',group,'180,130,65')
        for key,geom,label,color in [('three_class_roads',roads,'道路面：OSM位置与研究路幅','105,140,175'),('three_class_open_ground',scope.difference(buildings.union(roads)),'其他可通行地面：研究假设','25,175,150')]:
            feature={'type':'Feature','geometry':mapping(geom),'properties':{'CODE':key,'field_verified':False}}
            add_vector(project,vector_file(out,key,[feature],data['crs']),label,group,color)
        rows=[]
    for key,label,color in rows:
        if data['layers'].get(key):add_vector(project,vector_file(out,key,data['layers'][key],data['crs']),label,group,color)
    unknown_path=prepared/'unresolved_unknown_ground.geojson'
    if not unknown_path.exists():unknown_path=prepared/'unknown_ground.geojson'
    if unknown_path.exists():add_vector(project,unknown_path,'历史未知地面识别证据' if three else '尚未解决的地面：不放行',evidence_group,'220,70,90',visible=not three)
    for name,label in [('research_ground_hypotheses.geojson','具名研究地面假设：待核'),('research_owner_boundaries.geojson','派生共同边界研究修订：待核')]:
        path=prepared/name
        if path.exists():add_vector(project,path,label,evidence_group,'230,100,30',visible=not three)
    if data['layers'].get('shared_boundary_corridors'):
        add_vector(project,vector_file(out,'shared_boundary_corridors',data['layers']['shared_boundary_corridors'],data['crs']),'公共共边入口候选：受每组配额约束',evidence_group,'0,170,120',visible=not three)
    manual=data.get('manual_revision',{})
    if manual:
        changes=project.layerTreeRoot().addGroup('人工修订通道：候选与禁用')
        for key,label,color in [('passage_add_candidates','人工新增候选通道','0,170,120'),('passage_blocks','人工禁用通道','220,50,55')]:
            if manual.get(key):add_vector(project,vector_file(out,key,manual[key],data['crs']),label,changes,color)
    osm=Path(request.get('osm_reference_directory',out/'survey-data/references'))
    reference_group=project.layerTreeRoot().addGroup('OSM位置与存在性参照：中心线不表示路宽')
    for filename,label in [('osm_buildings.geojson','OSM建筑原始外包面'),('osm_roads.geojson','OSM道路原始中心线')]:
        path=osm/filename
        if path.is_file():
            copy=out/'evidence'/filename
            if path.resolve()!=copy.resolve():shutil.copy2(path,copy)
            add_vector(project,copy,label,reference_group,'130,150,165',visible=False)
    facts=read(Path(request['fixed_input_directory'])/'original-records.json');fixed=[]
    for role in ['SITE','IMB','BOITE']:
        for row in facts['layers'][role]:
            props=row.get('properties',row)
            if role=='BOITE' and props.get('TYPE')!='PBO':continue
            fixed.append({'geometry':row['geometry'],'properties':{'CODE':props.get('CODE'),'ROLE':role}})
    assets=add_vector(project,vector_file(out,'fixed_assets',fixed,facts['crs']),'原固定资产：坐标不变',group,'30,40,50',point=True)
    style_fixed_asset_roles(assets)
    images=project.layerTreeRoot().addGroup('实际分析影像：冻结输入，可切换')
    for provider in ['Google','Esri']:
        path=Path(request['vision_directory'])/provider/'imagery/source_imagery.tif'
        if not path.is_file():raise ValueError('MISSING_FROZEN_ANALYSIS_IMAGE:'+provider)
        layer=QgsRasterLayer(str(path),provider+' · 本轮分析输入','gdal')
        if not layer.isValid():raise ValueError('INVALID_ANALYSIS_IMAGE:'+provider)
        project.addMapLayer(layer,False);images.addLayer(layer).setItemVisibilityChecked(provider==request.get('primary_provider','Esri' if request['project_id']=='Plan' else 'Google'))
    # Online basemaps remain available for browsing; frozen input remains default.
    from urllib.parse import urlencode
    online=project.layerTreeRoot().addGroup('在线全球底图：与冻结分析输入分开')
    for name,url in [('Google','https://mt1.google.com/vt/lyrs=y&x={x}&y={y}&z={z}'),('Esri','https://services.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}'),('OSM','https://tile.openstreetmap.org/{z}/{x}/{y}.png')]:
        layer=QgsRasterLayer(urlencode({'type':'xyz','url':url,'zmin':0,'zmax':18 if name=='Esri' else 19},safe=':/'),name+' · 在线浏览','wms');project.addMapLayer(layer,False);online.addLayer(layer).setItemVisibilityChecked(False)
    project.setCrs(QgsCoordinateReferenceSystem('EPSG:32629'))
    scopes=data['layers'].get('design_scope',[])
    if scopes:
        extent=QgsRectangle(*unary_union([shape(row['geometry']) for row in scopes]).bounds)
    else:extent=QgsCoordinateTransform(assets.crs(),project.crs(),project).transformBoundingBox(assets.extent())
    extent.scale(1.03);project.viewSettings().setDefaultViewExtent(QgsReferencedRectangle(extent,project.crs()));project.setFilePathStorage(Qgis.FilePathType.Relative)
def seal_export(out,targets):
    file=out/'native-export-proof.json';proof=read(file) if file.exists() else {'status':'NATIVE_REOPEN_VERIFIED','files_sha256':{},'assets_sha256':{}}
    for target in targets:
        p=QgsProject()
        if not p.read(str(target)) or any(not l.isValid() for l in p.mapLayers().values()):raise ValueError('NATIVE_PROJECT_REOPEN_FAILED:'+target.name)
        proof['files_sha256'][target.name]=sha(target)
        for layer in p.mapLayers().values():
            source=Path(layer.source().split('|')[0])
            if source.is_file():
                if not source.resolve().is_relative_to(out.resolve()):raise ValueError('NATIVE_ASSET_OUTSIDE_JOB:'+str(source))
                proof['assets_sha256'][source.relative_to(out).as_posix()]=sha(source)
                if source.suffix.lower()=='.shp':
                    for suffix in ['.shx','.dbf','.prj','.cpg','.qml','.qmd']:
                        sidecar=source.with_suffix(suffix)
                        if sidecar.is_file():proof['assets_sha256'][sidecar.relative_to(out).as_posix()]=sha(sidecar)
        p.clear()
    # Bind the actual immutable interpretation and selected solver evidence as well.
    for folder in ['prepared','fixed-inputs','solve/delivery']:
        for source in (out/folder).rglob('*'):
            if source.is_file() and source.suffix.lower() in {'.json','.geojson'} and source.name!='prepared-proof.json':
                proof['assets_sha256'][source.relative_to(out).as_posix()]=sha(source)
    proof['verified_utc']=datetime.now(timezone.utc).isoformat();dump(file,proof)
def export_surfaces(request):
    out=Path(request['output_directory']);project=QgsProject();append_context(project,request);project.setTitle(request['project_id']+' 多源研究通行网络 · 待核项保留');target=out/'通行网络与待核项.qgz';assert project.write(str(target));project.clear();seal_export(out,[target]);write_report(request)
def export_results(request):
    from scripts.qgis_eight_layer_design import _build
    out=Path(request['output_directory']);solver=Path(request['solver_directory']);targets=[];packages={}
    for mode in ['COST','LENGTH']:
        source=solver/'delivery'/mode/'design-records.json'
        if not source.exists():raise ValueError('MISSING_FULL_CANDIDATE:'+mode)
        folder=out/'native'/mode;folder.parent.mkdir(exist_ok=True)
        if folder.exists():
            from uuid import uuid4
            folder=folder.with_name(mode+'-'+uuid4().hex[:8])
        _build(source,folder,None);project=QgsProject();assert project.read(str(folder/'PLAN_标准八层设计草案.qgz'));append_context(project,request);project.setTitle(request['project_id']+' · 多源研究 · '+mode);target=out/('候选_'+mode+'.qgz');assert project.write(str(target));project.clear();targets.append(target);packages[mode]=read(source)
    manual=read(Path(request['fixed_input_directory'])/'original-records.json');manual_cable=sum(float(r.get('properties',r).get('LONGUEUR') or 0) for r in manual['layers']['CABLE']);manual_infra=sum(float(r.get('properties',r).get('LONGUEUR') or 0) for r in manual['layers']['INFRASTRUCTURE']);manual_cost=None;manual_error=None
    try:
        from candidate_metrics import manual_summary
        comparison=manual_summary(manual,read(Path(request['fixed_input_directory'])/'source-profile.json'));manual_cost=comparison['total_without_contingency_mad'];dump(out/'manual-comparison.json',comparison)
    except (ValueError,KeyError,TypeError,RuntimeError) as error:manual_error=str(error)
    values={}
    for mode,p in packages.items():
        account=read(solver/'delivery'/mode/'accounting.json');c=sum(float(r['properties'].get('LONGUEUR') or 0) for r in p['layers']['CABLE']);i=sum(float(r['properties'].get('LONGUEUR') or 0) for r in p['layers']['INFRASTRUCTURE']);cost=account.get('total_mad',sum(account.get('cost_components_mad',{}).values()));values[mode]=[c,i,len(p['layers']['PTECH']),cost/10000,100*(1-cost/manual_cost) if manual_cost else None,100*(1-(c+i)/(manual_cable+manual_infra)) if manual_cable+manual_infra else None]
    labels=['光缆长度/m','土建字段长度/m','PTECH数量','成本/万MAD HT','成本下降率/%','联合字段长度下降率/%'];metrics=[[label,*[round(values[mode][idx],3) if isinstance(values[mode][idx],float) else values[mode][idx] for mode in ['COST','LENGTH']]] for idx,label in enumerate(labels)]
    dump(out/'multisource-result.json',{'status':'CURRENT_RESEARCH_CANDIDATES_NATIVE_VERIFIED','project_id':request['project_id'],'primary_provider':request.get('primary_provider','Esri' if request['project_id']=='Plan' else 'Google'),'metrics':metrics,'manual_comparison_error':manual_error,'official_acceptance':False,'field_verified':False,'research_assumptions_require_review':True});seal_export(out,targets);write_report(request)
def write_report(request):
    out=Path(request['output_directory']);timing=read(out/'stage-timings.json') if (out/'stage-timings.json').exists() else [];metrics=read(out/'multisource-result.json').get('metrics',[]) if (out/'multisource-result.json').exists() else []
    text='<!doctype html><meta charset="utf-8"><title>多源设计与计时</title><style>body{font:17px/1.7 Microsoft YaHei;max-width:1200px;margin:35px auto;color:#14334d}td,th{border:1px solid #acc3d4;padding:9px}table{border-collapse:collapse;width:100%}th{background:#14334d;color:white}</style><h1>'+request['project_id']+' 多源研究通行网络与阶段耗时</h1><p>固定源事实不动；保守研究包络及具名假设均保留待核，未称实勘或施工许可。缓存复用与实际新推理分开计时。</p><p><a href="通行网络与待核项.qgz">通行面与待核工程</a> · <a href="prepared/review_research_assumptions.html">逐处研究假设审查</a></p>'
    if metrics:text+='<h2>本轮完整候选指标</h2><table><tr><th>指标</th><th>成本</th><th>长度</th></tr>'+''.join('<tr>'+''.join('<td>'+html.escape(str(v))+'</td>' for v in row)+'</tr>' for row in metrics)+'</table>'
    text+='<h2>阶段记录</h2><table><tr><th>阶段</th><th>状态</th><th>耗时/秒</th></tr>'+''.join('<tr><td>'+html.escape(str(row.get('label',row.get('phase',''))))+'</td><td>'+html.escape(str(row.get('status','')) )+'</td><td>'+str(round(row.get('elapsed_seconds',0),3))+'</td></tr>' for row in timing)+'</table><p>完整记录：stage-timings.json / stage-timings.csv。若求解阻塞，没有成本或长度数字代表当前尚无完整可行方案。</p>'
    (out/'打开查看_多源设计与阶段耗时.html').write_text(text,'utf8')
if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf8');app=QgsApplication([],False);app.initQgis()
    for path in ['C:/Windows/Fonts/msyh.ttc','C:/Windows/Fonts/arial.ttf']:QFontDatabase.addApplicationFont(path)
    request=read(sys.argv[2]);start=time.perf_counter()
    if sys.argv[1]=='surfaces':export_surfaces(request)
    elif sys.argv[1]=='results':export_results(request)
    else:raise ValueError('UNKNOWN_EXPORT_KIND')
    print(json.dumps({'status':'NATIVE_EXPORT_VERIFIED','elapsed_seconds':time.perf_counter()-start}),flush=True);gc.collect();app.exitQgis()
