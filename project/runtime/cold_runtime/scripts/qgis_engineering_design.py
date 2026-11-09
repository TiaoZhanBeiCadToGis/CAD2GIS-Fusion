"""Native portable QGIS delivery of G31 optical engineering candidates."""
import gc
import hashlib
import json
from pathlib import Path
import shutil
import sys
import zipfile
from xml.etree import ElementTree
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import scripts.qgis_shared_homepass_preview
from qgis.core import (Qgis,QgsApplication,QgsProject,QgsVectorLayer,QgsRasterLayer,
    QgsCoordinateReferenceSystem,QgsMarkerSymbol,QgsLineSymbol,QgsFillSymbol,
    QgsReferencedRectangle,QgsMapSettings,QgsMapRendererParallelJob)
from qgis.PyQt.QtCore import QSize
from qgis.PyQt.QtGui import QColor


def run(folder):
    folder=Path(folder).resolve();gp=folder/'actual_routes.gpkg'
    sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
    original=sha(gp);comparison=json.loads((folder/'comparison.json').read_text(encoding='utf8'))
    app=QgsApplication([],False);app.initQgis();project=QgsProject()
    project.setTitle('PLAN 光学模型修正 · 全量需求 · 研究候选待审核');project.setCrs(QgsCoordinateReferenceSystem('EPSG:32629'))
    tree=project.layerTreeRoot();scenarios=tree.addGroup('实际连线对照：单选切换')
    groups=[scenarios.addGroup(t) for t in ['1 人工完整图：独立对照','2 G29：楼内盒独立馈入','3 G31：有根骨架与楼内串接']]
    backgrounds=tree.addGroup('地表资料：路宽、地面高度与许可待核')
    sources=tree.addGroup('原始粗轮廓与候选全集：按需查看')
    def add(name,title,group,kind,color,size,subset=None,hollow=False,dash=False):
        options=QgsVectorLayer.LayerOptions();options.forceReadOnly=True
        layer=QgsVectorLayer(str(gp)+'|layername='+name+'|option:IMMUTABLE=YES',title,'ogr',options)
        assert layer.isValid(),name
        if subset:assert layer.setSubsetString(subset)
        if kind=='line':symbol=QgsLineSymbol.createSimple(dict(line_color=color,line_width=str(size),line_style='dash' if dash else 'solid'))
        elif kind=='fill':symbol=QgsFillSymbol.createSimple(dict(color=color,outline_color='#bfc9cd',outline_width='.1'))
        else:symbol=QgsMarkerSymbol.createSimple(dict(name=kind,color='transparent' if hollow else color,
            outline_color=color,outline_width='.25',size=str(size)))
        layer.renderer().setSymbol(symbol);layer.setReadOnly(True);project.addMapLayer(layer,False);group.addLayer(layer);return layer
    imbs=[]
    for case,group in zip(['manual','old','new'],groups):
        imb=add('new_all_IMB','全部51栋 IMB / 1018需求',group,'square','#1e4143',2.1,hollow=True)
        assert imb.featureCount()==51;imbs.append(imb)
        if case=='manual':
            add('manual_SITE','人工 NRO / PM',group,'star','#b42b52',4.)
            add('manual_BOITE','人工 BPE',group,'triangle','#e9a12e',2.3,'"TYPE"=\'BPE\'')
            add('manual_BOITE','人工 PBO',group,'circle','#285b91',1.2,'"TYPE"=\'PBO\'')
            add('manual_CABLE','人工完整光缆（独立对照）',group,'line','#168575',.35)
        else:
            add(case+'_root','研究假定已知 NRO 根节点',group,'star','#b42b52',4.)
            bpe=add(case+'_bpe','光学 BPE：承载分叉不等于光学接续',group,'triangle','#e9a12e',2.3)
            pbo=add(case+'_pbo','PBO：同楼多盒叠加，属性查楼层与预留',group,'circle','#285b91',1.2)
            assert bpe.featureCount()==comparison[case]['bpe_count']
            assert pbo.featureCount()==comparison[case]['pbo_count']
            optical=add(case+'_complete_cables','光缆规格与负载：属性可查',group,'line','#3c77ba',.15)
            group.findLayer(optical.id()).setItemVisibilityChecked(False)
            if case=='new':
                add('new_shared_civil','建筑通道待核：未完整计价',group,'line','#e78821',.65,'"kind"=\'BUILDING_PASSAGE\'',dash=True)
                add('new_shared_civil','显式穿路待核：恢复与许可未计价',group,'line','#cb2860',.65,'"kind"=\'ROAD_CROSSING\'')
                add('new_shared_civil','根节点接入位置待核',group,'line','#a25a30',.55,'"kind"=\'ROOT_BOUNDARY_APPROACH\'')
                add('new_shared_civil','专用入户候选',group,'line','#2680b6',.3,'"kind"=\'BUILDING_ENTRY\'')
                civil=add('new_shared_civil','共享地面承载（新建假设）',group,'line','#168575',.4,'"kind"=\'FREE_GROUND\'')
            else:add('old_shared_civil','上一版共享承载',group,'line','#168575',.4)
    access=add('new_access_review','接续/分支/长距离牵引：待核位置，不等于大井',groups[-1],'diamond','#a147c5',1.8,hollow=True)
    groups[-1].findLayer(access.id()).setItemVisibilityChecked(False)
    add('surface_roofs','屋顶/建筑障碍：左侧补入内院，其余原轮廓保留',backgrounds,'fill','#e6e9ed',.1)
    add('assumed_road_surface','研究道路带：宽度待核，不是实测路缘',backgrounds,'fill','#dce3e8',.1)
    add('context_buildings','原 OSM 粗建筑轮廓：保持原始资料',sources,'fill','#b9ced3',.1)
    add('context_roads','原 OSM 道路中心线：参考，不是施工线',sources,'line','#8f9eab',.2)
    add('all_candidate_corridors','本次全图候选承载全集：未全部选用',sources,'line','#9aabb2',.15)
    sources.setItemVisibilityChecked(False)
    imagery_group=tree.addGroup('独立公开影像：日期与许可待核')
    raster=QgsRasterLayer(str(folder/'source_imagery.vrt'),'Esri World Imagery（影像日期未确认）','gdal')
    assert raster.isValid();project.addMapLayer(raster,False);imagery_group.addLayer(raster);imagery_group.setItemVisibilityChecked(False)
    scenarios.setIsMutuallyExclusive(True,2)
    extent=imbs[-1].extent();extent.combineExtentWith(civil.extent());extent.scale(1.13)
    project.viewSettings().setDefaultViewExtent(QgsReferencedRectangle(extent,project.crs()));project.setFilePathStorage(Qgis.FilePathType.Relative)
    qgz=folder/'PLAN_G31_三方对照待审核.qgz';project.setFileName(str(qgz));assert project.write()
    reopened=QgsProject();assert reopened.read(str(qgz));assert all(v.isValid() for v in reopened.mapLayers().values())
    with zipfile.ZipFile(qgz) as z:
        xml=ElementTree.fromstring(z.read(next(n for n in z.namelist() if n.endswith('.qgs'))))
        paths=[n.text for n in xml.findall('.//projectlayers/maplayer/datasource')]
        assert all(p and not Path(p.split('|')[0]).is_absolute() and '..' not in Path(p.split('|')[0]).parts for p in paths)
    settings=QgsMapSettings();settings.setLayers([n.layer() for n in tree.findLayers() if n.isVisible()]);settings.setDestinationCrs(project.crs())
    settings.setExtent(extent);settings.setOutputSize(QSize(1800,1100));settings.setBackgroundColor(QColor('white'))
    job=QgsMapRendererParallelJob(settings);job.start();job.waitForFinished();assert job.renderedImage().save(str(folder/'QGIS_G31预览.png'))
    target=folder.parent/'portability-check'/folder.name;target.mkdir(parents=True,exist_ok=False)
    for p in [gp,qgz,folder/'source_imagery.vrt',folder/'source_imagery.jpg']:shutil.copy2(p,target/p.name)
    moved=QgsProject();assert moved.read(str(target/qgz.name));assert all(v.isValid() for v in moved.mapLayers().values())
    report=dict(status='PASS',qgis_version=Qgis.QGIS_VERSION,valid_layers=len(reopened.mapLayers()),
        full_IMB_counts=[v.featureCount() for v in imbs],relative_paths=True,moved_folder_with_raster_reopen=True,
        source_gpkg_unchanged=sha(gp)==original,construction_grade=False)
    assert report['source_gpkg_unchanged'];(folder/'native-qgis-verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8');print(report,flush=True)
    moved.clear();reopened.clear();project.clear();del job,settings,moved,reopened,civil,imb,imbs,add,groups,group,backgrounds,sources,scenarios,tree,raster,imagery_group,pbo,bpe,optical,project
    gc.collect();app.exitQgis()


if __name__=='__main__':run(sys.argv[1])
