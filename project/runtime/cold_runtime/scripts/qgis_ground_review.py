"""A companion project for uncertain ground context, outside eight business layers."""
import gc
import json
from pathlib import Path
import shutil
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import scripts.qgis_shared_homepass_preview
from qgis.core import QgsApplication,QgsProject,QgsVectorLayer,QgsFillSymbol,QgsLineSymbol,Qgis


def build(folder):
    folder=Path(folder).resolve();project=QgsProject()
    primary=folder/'PLAN_标准八层设计草案.qgz'
    assert project.read(str(primary))
    group=project.layerTreeRoot().addGroup('地表核查：粗略与影像判读候选，非实测禁行边界')
    gp=folder/'review/ground_review.gpkg'
    for name,title,color,polygon in [
        ('original_coarse_outlines','原始粗建筑范围（保留原资料）','#c9a02e',True),
        ('roof_candidates','本轮建筑与院地轮廓（判读候选）','#d65d8b',True),
        ('uncertain_ground','地表分类待核（未确认为建筑障碍）','#e3a836',True),
        ('road_candidates','本轮道路范围（宽度与边界待核）','#28a1c1',True),
        ('manual_overlap_review','人工光缆重叠待核（不等于开挖许可）','#f59b2e',False)]:
        layer=QgsVectorLayer(str(gp)+'|layername='+name,title,'ogr')
        if not layer.isValid():
            if name in {'manual_overlap_review','uncertain_ground'}:continue
            raise ValueError('GROUND_REVIEW_LAYER:'+name)
        if polygon:symbol=QgsFillSymbol.createSimple(dict(color='0,0,0,0',outline_color=color,outline_width='.35',outline_style='dash'))
        else:symbol=QgsLineSymbol.createSimple(dict(line_color=color,line_width='.45',line_style='dash'))
        layer.renderer().setSymbol(symbol);project.addMapLayer(layer,False);group.addLayer(layer)
    group.setItemVisibilityChecked(False)
    project.setTitle('PLAN 八层设计与地表核查 · 未确认条件可切换查看')
    project.setFilePathStorage(Qgis.FilePathType.Relative)
    target=folder/'PLAN_八层与地表核查.qgz';project.setFileName(str(target));assert project.write()
    reopened=QgsProject();assert reopened.read(str(target))
    assert all(l.isValid() for l in reopened.mapLayers().values())
    assert len(reopened.layerTreeRoot().findGroup('设计成果：标准八层（草案待审核）').findLayers())==8
    moved=folder.parent/'portability-check'/(folder.name+'-ground-review')
    shutil.copytree(folder,moved)
    portable=QgsProject();assert portable.read(str(moved/target.name))
    assert all(l.isValid() for l in portable.mapLayers().values())
    report=dict(status='PASS',business_layers=8,uncertain_context_separate=True,reference_polygons_unfilled=True,
        moved_folder_reopen=True,official_acceptance=False)
    (folder/'ground-review-qgis-verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(report,flush=True)
    project.clear();reopened.clear();portable.clear()


def run(folder):
    app=QgsApplication([],False);app.initQgis()
    try:build(folder)
    finally:gc.collect();app.exitQgis()


if __name__=='__main__':run(sys.argv[1])
