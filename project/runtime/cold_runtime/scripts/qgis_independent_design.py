"""Native QGIS reopen and portable three-way viewing project for G28 PLAN."""
import gc
import hashlib
import json
from pathlib import Path
import shutil
import sys
import zipfile
from xml.etree import ElementTree
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import scripts.qgis_shared_homepass_preview  # runtime DLL and offscreen Qt setup only
from qgis.core import (Qgis, QgsApplication, QgsProject, QgsVectorLayer,
    QgsCoordinateReferenceSystem, QgsMarkerSymbol, QgsLineSymbol, QgsFillSymbol,
    QgsReferencedRectangle, QgsMapSettings, QgsMapRendererParallelJob)
from qgis.PyQt.QtCore import QSize
from qgis.PyQt.QtGui import QColor


def run(folder):
    folder = Path(folder).resolve(); gp = folder/'actual_routes.gpkg'
    original = hashlib.sha256(gp.read_bytes()).hexdigest()
    app = QgsApplication([], False); app.initQgis()
    project = QgsProject(); project.setTitle('PLAN · 全量场勘独立生成 · 研究候选待审核')
    project.setCrs(QgsCoordinateReferenceSystem('EPSG:32629'))
    tree = project.layerTreeRoot(); scenarios = tree.addGroup('三方方案：单选切换')
    groups = [scenarios.addGroup(s) for s in ['1 人工完整图（独立对照）', '2 历史智能（非独立冷启动）', '3 新独立场勘设计（待审核）']]
    context = tree.addGroup('公开背景：道路不是光缆')
    def add(name, title, group, kind, color, size, subset=None, hollow=False):
        options = QgsVectorLayer.LayerOptions(); options.forceReadOnly = True
        layer = QgsVectorLayer(str(gp)+'|layername='+name+'|option:IMMUTABLE=YES', title, 'ogr', options)
        assert layer.isValid(), name
        if subset:
            assert layer.setSubsetString(subset)
        if kind == 'line':
            symbol = QgsLineSymbol.createSimple(dict(line_color=color, line_width=str(size)))
        elif kind == 'fill':
            symbol = QgsFillSymbol.createSimple(dict(color=color, outline_color='#d5dce2', outline_width='.1'))
        else:
            symbol = QgsMarkerSymbol.createSimple(dict(name=kind, color='transparent' if hollow else color,
                outline_color=color, outline_width='.3' if hollow else '.1', size=str(size)))
        layer.renderer().setSymbol(symbol); layer.setReadOnly(True)
        project.addMapLayer(layer, False); group.addLayer(layer)
        return layer
    imb_layers = []
    for label, group in zip(['manual', 'historical', 'new'], groups):
        imb = add('manual_IMB' if label == 'manual' else 'new_all_IMB', '全部51个 IMB 需求点（空心方框）', group, 'square', '#08756b', 2.2, hollow=True)
        assert imb.featureCount() == 51; imb_layers.append(imb)
        if label == 'manual':
            add('manual_SITE', '原图 NRO / PM', group, 'star', '#bb2351', 4.)
            add('manual_BOITE', '原光学 BPE', group, 'triangle', '#e69b24', 2.2, '"TYPE"=\'BPE\'')
            add('manual_BOITE', '原 PBO', group, 'circle', '#2364a4', 1.2, '"TYPE"=\'PBO\'')
            add('manual_CABLE', '人工原始光缆', group, 'line', '#168d83', .32)
        else:
            add('new_root', '明确声明的研究 NRO 根节点', group, 'star', '#bb2351', 4.)
            add(label+'_bpe', '光学接续 BPE', group, 'triangle', '#e69b24', 2.2)
            add(label+'_pbo', 'PBO：同楼多盒坐标重合，属性可查', group, 'circle', '#2364a4', 1.2)
            add(label+'_complete_cables', '室外光缆实际路径', group, 'line', '#397dcc', .20)
            civil = add(label+'_shared_civil', '共享承载（土建计一次）', group, 'line', '#168d83', .4)
    add('context_roads', '公开道路背景（灰线，不是光缆）', context, 'line', '#d9dfe5', .13)
    add('context_buildings', '公开建筑轮廓', context, 'fill', '#edf0f3', .1)
    scenarios.setIsMutuallyExclusive(True, 2)
    extent = civil.extent(); extent.combineExtentWith(imb_layers[-1].extent()); extent.scale(1.10)
    project.viewSettings().setDefaultViewExtent(QgsReferencedRectangle(extent, project.crs()))
    project.setFilePathStorage(Qgis.FilePathType.Relative)
    qgz = folder/'PLAN_独立场勘设计_三方对照待审核.qgz'; project.setFileName(str(qgz)); assert project.write()
    reopened = QgsProject(); assert reopened.read(str(qgz))
    assert all(v.isValid() for v in reopened.mapLayers().values())
    with zipfile.ZipFile(qgz) as z:
        xml = ElementTree.fromstring(z.read(next(n for n in z.namelist() if n.endswith('.qgs'))))
        sources = [n.text for n in xml.findall('.//projectlayers/maplayer/datasource')]
        assert all(s and not Path(s.split('|')[0]).is_absolute() and '..' not in Path(s.split('|')[0]).parts for s in sources)
    settings = QgsMapSettings(); settings.setLayers([n.layer() for n in tree.findLayers() if n.isVisible()])
    settings.setDestinationCrs(project.crs()); settings.setExtent(extent); settings.setOutputSize(QSize(1600, 1000)); settings.setBackgroundColor(QColor('white'))
    job = QgsMapRendererParallelJob(settings); job.start(); job.waitForFinished()
    assert job.renderedImage().save(str(folder/'QGIS_新独立设计预览.png'))
    target = folder.parent/'portability-check'/folder.name; target.mkdir(parents=True, exist_ok=False)
    for source in [gp, qgz]:
        shutil.copy2(source, target/source.name)
    moved = QgsProject(); assert moved.read(str(target/qgz.name))
    assert all(v.isValid() for v in moved.mapLayers().values())
    report = dict(status='PASS', qgis_version=Qgis.QGIS_VERSION, valid_layers=len(reopened.mapLayers()),
                  all_IMB_counts=[v.featureCount() for v in imb_layers], relative_paths=True,
                  moved_folder_reopen=True, source_gpkg_unchanged=hashlib.sha256(gp.read_bytes()).hexdigest() == original)
    assert report['source_gpkg_unchanged']
    (folder/'native-qgis-verification.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(report, flush=True)
    moved.clear(); reopened.clear(); project.clear()
    del job, settings, moved, reopened, civil, imb, imb_layers, add, groups, group, context, scenarios, tree, project
    gc.collect(); app.exitQgis()


if __name__ == '__main__':
    run(Path(sys.argv[1]))
