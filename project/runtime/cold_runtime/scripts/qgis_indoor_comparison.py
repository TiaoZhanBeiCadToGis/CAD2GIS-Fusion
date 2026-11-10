"""Native read-only, portable QGIS three-way G25 viewing project."""
import os,sys,json,hashlib,gc,zipfile,shutil,sqlite3
from pathlib import Path
from xml.etree import ElementTree
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import scripts.qgis_shared_homepass_preview
from qgis.core import Qgis,QgsApplication,QgsProject,QgsVectorLayer,QgsCoordinateReferenceSystem,QgsMarkerSymbol,QgsLineSymbol,QgsFillSymbol,QgsReferencedRectangle,QgsMapSettings,QgsMapRendererParallelJob,QgsCategorizedSymbolRenderer,QgsRendererCategory
from qgis.PyQt.QtCore import QSize
from qgis.PyQt.QtGui import QColor


def run(root):
    app=QgsApplication([],False);app.initQgis();checks=[]
    for name in ['EJA02','PLAN','HCA02','HCA03']:
        d=root/name;gp=d/'actual_routes.gpkg'
        if not gp.exists():continue
        before=hashlib.sha256(gp.read_bytes()).hexdigest();s=json.loads((d/'comparison.json').read_text('utf8'))
        with sqlite3.connect('file:'+gp.as_posix()+'?mode=ro',uri=True) as con:available={v[0] for v in con.execute('select table_name from gpkg_contents')}
        project=QgsProject();project.setTitle(name+' 楼层／竖井约束三方对比（待确认）');project.setCrs(QgsCoordinateReferenceSystem('EPSG:26191'))
        tree=project.layerTreeRoot();scenarios=tree.addGroup('三方方案：单选切换');groups=[scenarios.addGroup(v) for v in ['1 原人工设计（原图口径）','2 旧智能（统一楼内条件）','3 新联合（楼层与竖井约束）']];context=tree.addGroup('公开道路建筑背景')
        def add(layer,title,group,kind,color,size,subset=None):
            options=QgsVectorLayer.LayerOptions();options.forceReadOnly=True
            v=QgsVectorLayer(str(gp)+'|layername='+layer+'|option:IMMUTABLE=YES',title,'ogr',options);assert v.isValid(),(name,layer)
            if subset:assert v.setSubsetString(subset)
            if kind=='line':symbol=QgsLineSymbol.createSimple({'line_color':color,'line_width':str(size)})
            elif kind=='fill':symbol=QgsFillSymbol.createSimple({'color':color,'outline_color':'#d0d9df','outline_width':'.1'})
            else:symbol=QgsMarkerSymbol.createSimple({'name':kind,'color':color,'size':str(size),'outline_color':'white','outline_width':'.1'})
            v.renderer().setSymbol(symbol);v.setReadOnly(True);project.addMapLayer(v,False);group.addLayer(v);return v
        for label,group in zip(['manual','old','new'],groups):
            if label=='manual':
                imb=add('manual_IMB','全部原始 IMB：路径／盒引用／缺证据',group,'square','#187f6a',2.)
                field='audit_status';categories=[('EXPLICIT_CABLE_PATH','#187f6a','square','光缆身份可达 IMB'),('BUILDING_PBO_PATH','#187f6a','square','原图楼栋已关联可达PBO'),('BOX_REFERENCE_PATH','#de9227','square','服务盒可达，楼栋关系待核'),('SOURCE_RELATION_UNRESOLVED','#bb2351','cross2','原图关联／上游待核'),('BOX_REFERENCE_ONLY_PENDING_DROP','#de9227','square','旧审计：服务盒可达，楼栋关系未分级'),('UNROUTED_PENDING','#bb2351','cross2','旧审计：原图关联／上游待核')]
                add('manual_SITE','原 SITE / PM / NRO',group,'star','#bb2351',3.8)
                add('manual_BOITE','原 BPE',group,'triangle','#de9227',2.3,'"TYPE" = \'BPE\'');add('manual_BOITE','原 PBO',group,'circle','#245d93',1.3,'"TYPE" = \'PBO\'')
                line=add('manual_CABLE','原图全部光缆（含原有楼内表示）',group,'line','#187f6a',.28)
            else:
                imb=add(label+'_all_IMB','全部 IMB：接入候选／未接入',group,'square','#187f6a',2.)
                field='status';categories=[('ROUTED_CANDIDATE_INDOOR_PENDING','#187f6a','square','有根路径候选，楼内待确认'),('UNROUTED_PENDING','#bb2351','cross2','未接入，待补证据'),('PARTIAL_OR_INVALID_PENDING','#bb2351','cross2','需求未完整满足'),('ZERO_DEMAND','#8e989f','square','零需求')]
                add('survey_root','本轮固定场勘根节点',group,'star','#bb2351',3.8)
                add(label+'_bpe','光学接续 BPE',group,'triangle','#de9227',2.3);add(label+'_pbo','真实盒记录（同入口重合；层分配见 JSON／示意图）',group,'circle','#245d93',1.3)
                if label=='new' and 'restored_IMB' in available:
                    add('restored_IMB','本轮恢复的4栋 IMB（归属／入口待审核）',group,'circle','#ba3785',1.8)
                    add('new_access_shared_civil','本轮新增绕障／沿墙／共享承载',group,'line','#ba3785',.65)
                add(label+'_complete_cables','实际室外光缆',group,'line','#457dc1',.23);line=add(label+'_shared_civil','共享土建，仅计一次',group,'line','#187f6a',.45)
            cats=[]
            for value,color,marker,title in categories:
                sym=QgsMarkerSymbol.createSimple({'name':marker,'color':'transparent' if marker=='square' else color,'outline_color':color,'outline_width':'.35','size':'2.0'})
                cats.append(QgsRendererCategory(value,sym,title))
            imb.setRenderer(QgsCategorizedSymbolRenderer(field,cats));assert imb.featureCount()==s['all_buildings']
        add('context_roads','公开道路',context,'line','#d5dce2',.14);add('context_buildings','公开建筑轮廓',context,'fill','#edf0f3',.1)
        scenarios.setIsMutuallyExclusive(True,2);extent=line.extent();extent.combineExtentWith(project.mapLayersByName('原图全部光缆（含原有楼内表示）')[0].extent());extent.scale(1.08)
        project.viewSettings().setDefaultViewExtent(QgsReferencedRectangle(extent,project.crs()));project.setFilePathStorage(Qgis.FilePathType.Relative)
        file=d/(name+'_三方楼内约束待审核.qgz');project.setFileName(str(file));assert project.write()
        reopened=QgsProject();assert reopened.read(str(file));assert all(v.isValid() and v.featureCount()>=0 for v in reopened.mapLayers().values())
        with zipfile.ZipFile(file) as z:
            xml=ElementTree.fromstring(z.read(next(n for n in z.namelist() if n.endswith('.qgs'))));sources=[v.text for v in xml.findall('.//projectlayers/maplayer/datasource')]
            assert all(v and not Path(v.split('|')[0]).is_absolute() and '..' not in Path(v.split('|')[0]).parts for v in sources)
        settings=QgsMapSettings();settings.setLayers([n.layer() for n in tree.findLayers() if n.isVisible()]);settings.setDestinationCrs(project.crs());settings.setExtent(extent);settings.setOutputSize(QSize(1400,900));settings.setBackgroundColor(QColor('white'))
        job=QgsMapRendererParallelJob(settings);job.start();job.waitForFinished();assert job.renderedImage().save(str(d/'QGIS_new_preview.png'))
        assert hashlib.sha256(gp.read_bytes()).hexdigest()==before
        result=dict(project=name,status='PASS',qgis_version=Qgis.QGIS_VERSION,valid_layers=len(reopened.mapLayers()),invalid_layers=[],all_IMB_visible_in_each_scenario=True,relative_paths=True,source_geopackage_unchanged=True)
        if name=='PLAN':
            target=root/'portability_check/PLAN';target.mkdir(parents=True,exist_ok=True)
            for src in [gp,file]:shutil.copy2(src,target/src.name)
            moved=QgsProject();assert moved.read(str(target/file.name));assert all(v.isValid() for v in moved.mapLayers().values());moved.clear();del moved;result['moved_folder_reopen']='PASS'
        checks.append(result);print(result,flush=True);del job,settings;project.clear();reopened.clear();del add,project,reopened,line,imb,tree,group,groups,context,scenarios;gc.collect()
    (root/'qgis_validation.json').write_text(json.dumps(checks,ensure_ascii=False,indent=2),encoding='utf8')
    QgsProject.instance().clear();app.exitQgis()


if __name__=='__main__':run(Path(sys.argv[1]).resolve())
