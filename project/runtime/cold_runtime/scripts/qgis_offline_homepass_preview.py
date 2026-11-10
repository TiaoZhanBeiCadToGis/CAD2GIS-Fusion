"""Build, reopen and render all three portable projects in the actual QGIS runtime."""
import gc
import json
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.qgis_shared_homepass_preview import (
    QColor,
    Qgis,
    QgsApplication,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsFillSymbol,
    QgsLineSymbol,
    QgsMapRendererParallelJob,
    QgsMapSettings,
    QgsMarkerSymbol,
    QgsProject,
    QgsReferencedRectangle,
    QgsVectorLayer,
    QSize,
)


def main(root):
    root = Path(root).resolve()
    app = QgsApplication([], False); app.initQgis()
    previous = root/'previous_plan'
    manifest = json.loads((previous/'baseline_input/design_input_manifest.json').read_text(encoding='utf-8'))
    source = previous/'baseline_input'/next(f['path'] for f in manifest['files'] if f['role'] == 'GPKG')
    comparison = json.loads((root/'comparison.json').read_text(encoding='utf-8'))
    names = [('baseline', '印尼_A_保留原设备_待审核'), ('online', '印尼_B_原线上增设_待审核'),
             ('expanded', '印尼_C_原线外联合选址_待审核')]
    checks = []
    for kind, name in names:
        project = QgsProject(); project.setCrs(QgsCoordinateReferenceSystem('EPSG:32651')); project.setTitle(name)
        layers = []
        def add(path, layer_name, title, color, shape, size, *, project=project, layers=layers):
            layer = QgsVectorLayer(f'{path}|layername={layer_name}', title, 'ogr')
            assert layer.isValid(), (path, layer_name)
            if shape == 'line':
                symbol = QgsLineSymbol.createSimple({'line_color': color, 'line_width': size})
            elif shape == 'fill':
                symbol = QgsFillSymbol.createSimple({'color': color, 'outline_color': '#cad2d7', 'outline_width': '.1'})
            else:
                symbol = QgsMarkerSymbol.createSimple({'name': shape, 'color': color, 'size': size,
                                                       'outline_color': '#ffffff', 'outline_width': '.12'})
            layer.renderer().setSymbol(symbol)
            layer.setAbstract('待审核设计候选；公开道路不能证明管道、安装或施工许可。' if path != source else '保留原转换事实，不被候选覆盖。')
            project.addMapLayer(layer); layers.insert(0, layer)
            return layer
        add(root/'public_context/context.gpkg', 'building_footprints', 'OSM建筑 © OpenStreetMap contributors / ODbL', '#e7ebef', 'fill', '.1')
        add(root/'public_context/context.gpkg', 'road_centerlines', 'OSM道路中心线（非已确认管道）', '#bcc5cc', 'line', '.22')
        add(source, 'INFRASTRUCTURE', '原承载', '#bac5cb', 'line', '.2')
        add(source, 'CABLE', '原光缆', '#687f8c', 'line', '.2')
        if kind == 'expanded':
            path = root/'expanded_candidates.gpkg'
            drop = add(path, 'EXPANDED_DROP', '逐户接入候选', '#1c8c91', 'line', '.3')
            add(path, 'NEW_INFRA', '新建承载支路候选（施工待核）', '#ed8544', 'line', '.65')
            add(path, 'EXPANDED_FEEDER', '共享馈线（芯数/光学功能待核）', '#a95b21', 'line', '.35')
            add(path, 'NEW_PTECH', '新增支撑（杆/井/挂点待定）', '#f1c2a2', 'circle', '1.5')
            add(path, 'EXPANDED_BOX', '新增PBO/FAT候选（含原线上/外）', '#d34824', 'diamond', '2.5')
        else:
            shared = kind == 'online'
            path = previous/('shared_candidates.gpkg' if shared else 'baseline_routes.gpkg')
            drop = add(path, 'SHARED_DROP' if shared else 'BASELINE_DROP', '逐户接入候选', '#31938d' if shared else '#9874aa', 'line', '.3')
            if shared:
                add(path, 'SHARED_FEEDER', '原线上共享馈线', '#a95b21', 'line', '.35')
                add(path, 'PROPOSED_BOX', '原线上新增盒体候选', '#d99a23', 'triangle', '2.5')
        assert drop.featureCount() == comparison['scenarios'][kind]['coverage']
        add(source, 'BOITE', '原FAT（全部保留）', '#263d4d', 'square', '2')
        add(source, 'SITE', '原SITE/FDT', '#bb294c', 'star', '4')
        imb = add(source, 'IMB', '682个场勘需求参考点', '#366caa', 'circle', '1.3')
        extent = QgsCoordinateTransform(imb.crs(), project.crs(), project).transformBoundingBox(imb.extent()); extent.scale(1.10)
        project.viewSettings().setDefaultViewExtent(QgsReferencedRectangle(extent, project.crs()))
        project.setFilePathStorage(Qgis.FilePathType.Relative)
        path = root/(name+'.qgz'); project.setFileName(str(path)); assert project.write()
        reopened = QgsProject(); assert reopened.read(str(path))
        assert all(l.isValid() for l in reopened.mapLayers().values())
        with zipfile.ZipFile(path) as archive:
            xml = ElementTree.fromstring(archive.read(next(n for n in archive.namelist() if n.endswith('.qgs'))))
            sources = [e.text for e in xml.findall('.//projectlayers/maplayer/datasource')]
            assert all(s and not Path(s.split('|')[0]).is_absolute() and '..' not in Path(s.split('|')[0]).parts for s in sources)
        settings = QgsMapSettings(); settings.setLayers(layers); settings.setDestinationCrs(project.crs())
        settings.setExtent(extent); settings.setOutputSize(QSize(1800, 1300)); settings.setBackgroundColor(QColor('white'))
        job = QgsMapRendererParallelJob(settings); job.start(); job.waitForFinished()
        assert job.renderedImage().save(str(root/(name+'_QGIS预览.png')))
        checks.append({'project': path.name, 'qgis_version': Qgis.QGIS_VERSION, 'valid_layers': len(reopened.mapLayers()),
                       'relative_paths': True, 'invalid_layers': [], 'counts': {l.name(): l.featureCount() for l in reopened.mapLayers().values()}})
        del job, settings
        project.clear(); reopened.clear()
        del add, layers, drop, imb, project, reopened
    (root/'qgis_validation.json').write_text(json.dumps(checks, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(checks, ensure_ascii=False, indent=2), flush=True)
    gc.collect(); QgsProject.instance().clear(); app.exitQgis()


if __name__ == '__main__':
    main(sys.argv[1])
