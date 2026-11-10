"""Bundle local survey presets and tested multi-source runtime into existing plugin."""
from pathlib import Path
import sys,shutil,json,hashlib,os,re
ROOT=Path(__file__).resolve().parents[2];PACKAGE=Path(os.environ.get('FIBERWEAVE_PACKAGE_ROOT',ROOT/'.codex-build/fiberweave-cold-start-integration/package/fiberweave'));ENGINE=PACKAGE/'engine';RUNTIME=ENGINE/'cold_runtime';TOOLS=RUNTIME/'multisource_runtime';TOOLS.mkdir(exist_ok=True)
VERSION=os.environ.get('FIBERWEAVE_PACKAGE_VERSION','1.5.3')
if not re.fullmatch(r'\d+\.\d+\.\d+',VERSION):raise ValueError('INVALID_PACKAGE_VERSION')
sys.stdout.reconfigure(encoding='utf8')
sys.path.insert(0,str(ROOT/'project'))
from cad2gis.design.multisource_routing_job import _copy_immutable_asset
def read(p):return json.loads(Path(p).read_text('utf8'))
def dump(p,v):p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(v,ensure_ascii=False,indent=2),'utf8')
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()

def package_review(value,data):
    """Keep source bytes immutable; only crop indexes contain relocatable paths."""
    directory=data/'review-evidence';directory.mkdir(exist_ok=True);copied={}
    def asset(path,index=False):
        source=Path(path).resolve();key=(str(source),index)
        if key in copied:return copied[key]
        name=sha(source)[:12]+'_'+source.name;target=directory/name
        token='${DATA_ROOT}/review-evidence/'+name;copied[key]=token
        if index:dump(target,walk(read(source)))
        else:_copy_immutable_asset(source,target)
        return token
    def walk(item,key=''):
        if isinstance(item,dict):return {k:walk(v,k) for k,v in item.items()}
        if isinstance(item,list):return [walk(v,key) for v in item]
        if isinstance(item,str) and key not in {'baseline_directory','output_directory'}:
            path=Path(item)
            if path.is_absolute() and path.is_file():return asset(path,index=key=='crop_index')
        return item
    return walk(value)
for name in ['multisource_surface_contract.py','multisource_routing_job.py']:
    for engine in [ENGINE,RUNTIME]:shutil.copy2(ROOT/'project/cad2gis/design'/name,engine/'cad2gis/design'/name)
shutil.copy2(ROOT/'project/qgis_plugin/tracenet_cad2gis/presenter.py',PACKAGE/'presenter.py')
for engine in [ENGINE,RUNTIME]:
    shutil.copy2(ROOT/'project/scripts/build_qgis_project.py',engine/'scripts/build_qgis_project.py')
    (engine/'config').mkdir(exist_ok=True)
    shutil.copy2(ROOT/'docs/design/plan_constraints_20261105.json',engine/'config/plan_constraints_20261105.json')
for name in ['vision_sources.py','local_model_runner.py','prepare_surfaces.py','road_review.py','research_ground_review.py','boundary_regularization.py','straight_roof_envelopes.py','three_class_surfaces.py','plan_ground_footprints.py','primitive_reference_surfaces.py','entry_quota.py','shared_entry_policy.py','manual_surface_review.py','manual_graph_constraints.py','public_route_simplification.py','courtyard_entry_routing.py','plan_solver.py','eja_solver.py','multisource_worker.py','prepare_project_job.py','export_multisource.py','candidate_metrics.py','portal_entry_admission.py']:
    if name=='manual_graph_constraints.py' and not Path(__file__).with_name(name).is_file():continue
    shutil.copy2(Path(__file__).with_name(name),TOOLS/name)
generic_sources=[source for source in sorted(Path(__file__).parent.glob('generic*.py'))
                 if source.name!='generic_project_panel.py' and not source.name.startswith('test')]
for source in generic_sources:shutil.copy2(source,TOOLS/source.name)
override_sources=sorted(Path(__file__).with_name('engine_overrides').glob('*.py'))
for source in override_sources:shutil.copy2(source,RUNTIME/'cad2gis/design'/source.name)
missing_backends=[source.name for source in generic_sources if not (TOOLS/source.name).is_file()]
if missing_backends:raise ValueError('GENERIC_BACKENDS_MISSING:'+','.join(missing_backends))
print('BUNDLED_GENERIC_BACKENDS',','.join(source.name for source in generic_sources),flush=True)
print('BUNDLED_ENGINE_OVERRIDES',','.join(source.name for source in override_sources),flush=True)
support=TOOLS/'plan_support';support.mkdir(exist_ok=True)
for name in ['fresh_solve.py','experiment.py','shared_boundary_portals.py','well_review_compat.py','constraint_gate.py','audit_constraints.py','source_accounting.py','deliver_cold.py']:
    source=Path(__file__).with_name('plan_support')/name
    if not source.is_file():source=ROOT/'.codex-build/plan-group-portals'/name
    shutil.copy2(source,support/name)
g64=ROOT/'project/data/output/local_confidential/plugin_demo_analysis/g64_local_vision_probe_20261103';models={'model_python':str(g64/'.venv/Scripts/python.exe'),'models':{'BUILDING':{'path':str(g64/'models/buildings_ramp_XUnet_256.onnx'),'sha256':'97cdf2d6c45daad8367efdb86dbb421a40926a50d4b493df6e71360b0cb03920'},'ROAD':{'path':str(g64/'models/road_segmentation_model_with_metadata_26_10_22.onnx'),'sha256':'00593a8171857a707a0b32498126def40e77c853780a8f2c6a7eb159167d686a'}}}
for pid in ['Plan','EJA02']:
    base=ROOT/'outputs/multisource-routing-20261106'/pid;bundle=PACKAGE/'surveys/multisource'/pid;data=bundle/'data';data.mkdir(parents=True,exist_ok=True)
    sr=read(base/'surface-request-v2.json');fixed=data/'base-inputs';fixed.mkdir(exist_ok=True)
    for f in Path(sr['old_input_directory']).glob('*.json'):shutil.copy2(f,fixed/f.name)
    shutil.copy2(sr['latest_interpretation_file'],data/'latest-interpretation.json')
    references=data/'references';references.mkdir(exist_ok=True)
    for key,name in [('osm_buildings_file','osm_buildings.geojson'),('osm_roads_file','osm_roads.geojson')]:
        if sr.get(key):shutil.copy2(sr[key],references/name)
    reference_root=Path(os.environ.get('FIBERWEAVE_REFERENCE_ROOT','C:/Users/ssss/Documents/FiberWeave/三类地面与人工修订_20261107'))
    reference_source=reference_root/('Plan_人工修订草案' if pid=='Plan' else 'EJA02')/'prepared'
    reference=data/'reference-surfaces';reference.mkdir(exist_ok=True)
    for name in ['design-surfaces.json','admission.json','record.json']:
        source=reference_source/name
        if source.is_file():shutil.copy2(source,reference/name)
        elif name!='record.json':raise ValueError('PRIMITIVE_REFERENCE_BASELINE_REQUIRED:'+str(source))
    cache=data/'vision-cache';cache.mkdir(exist_ok=True);sources=[]
    for source in sr['sources']:
        provider=source['provider'];dest=cache/provider;dest.mkdir(exist_ok=True)
        image_dir=Path(source['image_path']).parent;shutil.copytree(image_dir,dest/'imagery',dirs_exist_ok=True,copy_function=_copy_immutable_asset)
        for kind in ['building','road']:
            original=Path(source[kind+'_contract']).parent;shutil.copytree(original,dest/'results'/(kind+'_full'),dirs_exist_ok=True,copy_function=_copy_immutable_asset)
        sources.append({'provider':provider,'image_path':str(dest/'imagery/source_imagery.jpg'),'image_metadata':str(dest/'imagery/imagery-source.json'),'building_contract':str(dest/'results/building_full/candidate_contract.json'),'road_contract':str(dest/'results/road_full/candidate_contract.json')})
    dump(cache/'sources.json',sources)
    # Review evidence references remain explicit local datasets; weights are not redistributed.
    revision=base/('surfaces-v4' if (base/'surfaces-v4/patch_ledger.json').exists() else 'surfaces-v3')
    complete=base/'research-review-v4-complete-request.json'
    courtyard=ROOT/'outputs/routing-regression-audit-20261106/courtyard-ground-diagnosis/research-review-v5-courtyards-complete-request.json'
    if pid=='Plan' and courtyard.is_file():complete=courtyard
    new_review=ROOT/'outputs/routing-regression-audit-20261107/road-review/Plan-complete-research-on-road-raw-request.json'
    if pid=='Plan' and new_review.is_file():complete=new_review
    review=read(complete) if complete.is_file() else read(revision/'patch_ledger.json')['request'];review['accepted_research_assumptions']=True
    review=package_review(review,data)
    wrapper={'confirmed':True,'patches':[{'id':r['id']} for r in review.get('ground_hypotheses',[])+review.get('owner_patches',[])+review.get('scope_patches',[])],'request':review}
    dump(data/'research-patches.json',wrapper)
    road_request=ROOT/'outputs/routing-regression-audit-20261107/road-review'/(pid+'-road-reviewed-prepare-request.json')
    if road_request.is_file():dump(data/'road-review.json',package_review(read(road_request).get('road_review',{}),data))
    boundary_config={'enabled':True,'generic':{'enabled':True,'max_deviation_m':.5,'minimum_corner_leg_m':1.5},'visual_reference_policy':'USER_AUTHORIZED_UNCERTAIN_VISUAL_REFERENCE_REGULARIZATION'}
    boundary_request=ROOT/'config/plan_boundary_regularization_20261107.json'
    if pid=='Plan':
        if not boundary_request.is_file():raise ValueError('USER_CONFIRMED_PLAN_BOUNDARY_CONFIG_REQUIRED')
        boundary_config=read(boundary_request)
        boundary_config.pop('source_refs',None)  # The stage binds the current input bytes.
    if pid=='EJA02':
        boundary_config['generic']={'enabled':False}
        boundary_config['outward_facade_fit']={'enabled':True,'max_outward_evidence_m':2.,'confirmed_adjacencies':[{'owners':['EJA02-MRJ02-BAT-00257','EJA02-MRJ02-BAT-00258'],'no_public_gap':True,'authorization':'USER_CONFIRMED_ADJACENCY','maximum_reference_gap_m':10.}]}
    dump(data/'boundary-regularization.json',boundary_config)
    dump(data/'three-class.json',{'enabled':True,'margin_each_side_m':.25,
        'lane_width_m':3.25,'policy':'USER_ACCEPTED_THREE_CLASS_RESEARCH_OTHER_LAND_OPEN'})
    if pid=='Plan':
        dump(data/'plan-ground-footprints.json',{'enabled':True,'expected_buildings':51,
            'preserve_pending_owners':['JAD-MAR-BAT-0008','JAD-MAR-BAT-0009'],
            'thin_appendage_width_overrides':{'JAD-MAR-BAT-0009':1.0}})
    files={p.relative_to(cache).as_posix():sha(p) for p in cache.rglob('*') if p.is_file()}
    config={'base_inputs':'base-inputs','latest_interpretation':'latest-interpretation.json','osm_buildings':'references/osm_buildings.geojson','osm_roads':'references/osm_roads.geojson','primary_provider':'Esri' if pid=='Plan' else 'Google','research_patch_config':'research-patches.json','google_source':{'jpeg':'vision-cache/Google/imagery/source_imagery.jpg','geotiff':'vision-cache/Google/imagery/source_imagery.tif','metadata':'vision-cache/Google/imagery/imagery-source.json'}}
    config['boundary_regularization_config']='boundary-regularization.json'
    config['three_class_config']='three-class.json'
    config['surface_model']='VISION' if pid=='EJA02' else 'PRIMITIVES'
    config['reference_surface_directory']='reference-surfaces'
    if pid=='Plan':
        shutil.copy2(ROOT/'config/plan_road_building_review_20261107.json',data/'road-building-review.json')
        config['road_building_review_config']='road-building-review.json'
        config['footprint_shape_policy']='REFERENCE_POLYGON'
    config['maximum_shared_boundary_entries_per_group']=3
    config['allow_shared_boundary_entry']=pid=='Plan'
    if pid=='Plan':config['plan_ground_footprint_config']='plan-ground-footprints.json'
    if (data/'road-review.json').is_file():config['road_review_config']='road-review.json'
    manifest={'format':'fiberweave.multisource-survey.v1','project_id':pid,'name':pid+' 多源研究通行设计','data_directory':'data','config':config,'model_config':models,'prepared_cache':{'directory':'data/vision-cache','files_sha256':files},'research_scope':'USER_ACCEPTED_RESEARCH_ASSUMPTION_NOT_SURVEYED','phases':{},'project_data_sha256':{p.relative_to(data).as_posix():sha(p) for p in data.rglob('*') if p.is_file()}}
    dump(bundle/'project.json',manifest);print('BUNDLED_PROJECT',pid,len(files),flush=True)
    result_root=Path(os.environ.get('FIBERWEAVE_RESULT_ROOT',ROOT/'outputs/multisource-routing-20261106/交付'))
    current=result_root/(pid+'_简化几何参考' if (result_root/(pid+'_简化几何参考')).is_dir() else ('Plan_人工修订草案' if pid=='Plan' and (result_root/'Plan_人工修订草案').is_dir() else ('Plan_修订预览' if pid=='Plan' and (result_root/'Plan_修订预览').is_dir() else pid)))
    if (result_root/(pid+'_简化参考_项目规则')).is_dir():current=result_root/(pid+'_简化参考_项目规则')
    if pid=='Plan' and (result_root/'Plan_道路建筑联合修正').is_dir():current=result_root/'Plan_道路建筑联合修正'
    if pid=='Plan' and (result_root/'Plan_逐栋多边形修正').is_dir():current=result_root/'Plan_逐栋多边形修正'
    if pid=='Plan' and (result_root/'Plan_全邻接共边修正').is_dir():current=result_root/'Plan_全邻接共边修正'
    if pid=='Plan' and (result_root/'Plan_完整共边轮廓修正').is_dir():current=result_root/'Plan_完整共边轮廓修正'
    dump(bundle/'latest-delivery.json',{'project_id':pid,'directory':str(current),'status':'PROVISIONAL_RESEARCH_REFERENCE_CURRENT_MACHINE'})
wb=ENGINE/'qgis_plugin/cad2gis_design/workbench'
for source,target in [('multisource_panel.py','multisource.py'),('imagery_panel.py','imagery.py'),
    ('generic_project_panel.py','generic_project.py'),
    ('workbench_live.py','live.py'),('workbench_layout.py','adaptive_layout.py'),
    ('workbench_topology.py','topology_panel.py'),('manual_surface_panel.py','manual_surface.py')]:
    shutil.copy2(Path(__file__).with_name(source),wb/target)
shutil.copy2(Path(__file__).with_name('manual_selection_style.py'),wb/'manual_selection_style.py')
live=wb/'live.py';text=live.read_text('utf8')
if 'from .multisource import MultisourceRoutingPanel' not in text:
    text=text.replace('from .imagery import ImageryPanel','from .imagery import ImageryPanel\nfrom .multisource import MultisourceRoutingPanel')
    marker="        self.tabs.addTab(self.imagery, '影像')";assert text.count(marker)==1
    text=text.replace(marker,marker+"\n        self.multisource = MultisourceRoutingPanel(self)\n        self.tabs.addTab(self.multisource, '多源通行设计')")
    text=text.replace('        self.cold.dispose()','        self.multisource.dispose()\n        self.cold.dispose()');live.write_text(text,'utf8')
text=live.read_text('utf8')
if '旧地表入口已归档' not in text:
    text=text.replace("self.tabs.addTab(self.cold, '场勘新设计')","self.tabs.addTab(self.cold, '历史设计回查')")
    text=text.replace("        self.tabs.addTab(self.multisource, '多源通行设计')","        self.tabs.addTab(self.multisource, '多源通行设计')\n        self.cold.start.setEnabled(False)\n        self.cold.start.setText('旧地表入口已归档，请使用多源通行设计')")
    text=text.replace("('cold','场勘新设计','mActionAddPolyline.svg',self.cold)","('cold','多源通行设计','mActionAddPolyline.svg',self.multisource)")
    live.write_text(text,'utf8')
plugin=PACKAGE/'plugin.py';text=plugin.read_text('utf8')
if 'def show_multisource_design(self):' not in text:
    marker='    def initProcessing(self):';assert text.count(marker)==1
    text=text.replace(marker,"        if getattr(self, 'multisource_action', None) is None:\n            self.multisource_action = QAction('FiberWeave 多源通行网络与方案', self.iface.mainWindow())\n            self.multisource_action.triggered.connect(self.show_multisource_design)\n            self.iface.addPluginToMenu(self.MENU, self.multisource_action)\n\n"+marker)
    text=text.replace("for name in ('cold_start_action','imagery_action'):","for name in ('cold_start_action','imagery_action','multisource_action'):")
    text+='\n    def show_multisource_design(self):\n        if self.workbench is None:self.show_workbench()\n        self.workbench.toolbar.show();self.workbench.show();self.workbench.raise_()\n        self.workbench.tabs.setCurrentWidget(self.workbench.multisource)\n';plugin.write_text(text,'utf8')
text=plugin.read_text('utf8').replace('self.workbench.tabs.setCurrentWidget(self.workbench.cold)','self.workbench.tabs.setCurrentWidget(self.workbench.multisource)');plugin.write_text(text,'utf8')
if os.environ.get('FIBERWEAVE_PRESERVE_METADATA')!='1':
    metadata=PACKAGE/'metadata.txt';text=metadata.read_text('utf8');text=re.sub(r'^version=.*$', 'version='+VERSION,text,flags=re.M)
    text=re.sub(r'^about=.*$', 'about='+VERSION+' 技术预览：逐IMB独立面、凸凹直边多边形、区分IMB与PBO；Plan结合Esri与OSM联合复核道路和建筑，绑定影像来源并保留原始OSM。Plan共边入群每组最多3处，EJA02默认禁止；其余工程约束保留。',text,flags=re.M);metadata.write_text(text,'utf8')
print('MULTISOURCE_RUNTIME_AND_UI_BUILT',flush=True)
