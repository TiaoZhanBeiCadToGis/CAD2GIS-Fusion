"""Build and actually reopen both scenario projects with the QGIS Python runtime."""
import json
import os
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_dll_handles = []
if os.name == 'nt' and hasattr(os, 'add_dll_directory'):
    prefix = Path(os.environ.get('OSGEO4W_ROOT', 'D:/Tools/QGIS 3.44.13'))
    for directory in [prefix / 'bin', prefix / 'apps/qt5/bin', prefix / 'apps/qgis-ltr/bin', prefix / 'apps/Python312']:
        if directory.is_dir():
            _dll_handles.append(os.add_dll_directory(str(directory)))

from qgis.core import (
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
)
from qgis.PyQt.QtCore import QSize
from qgis.PyQt.QtGui import QColor


def main(root):
    root = Path(root).resolve()
    app = QgsApplication([], False)
    app.initQgis()
    manifest = json.loads((root / 'baseline_input/design_input_manifest.json').read_text(encoding='utf-8'))
    source = root / 'baseline_input' / next(f['path'] for f in manifest['files'] if f['role'] == 'GPKG')
    metrics = json.loads((root / 'comparison.json').read_text(encoding='utf-8'))['metrics']
    checks = []
    for shared, name in [(False, '印尼_保留原设备_待审核'), (True, '印尼_新增共享盒体_待审核')]:
        project = QgsProject()
        project.setCrs(QgsCoordinateReferenceSystem('EPSG:32651'))
        project.setTitle(name)
        layers = []
        def add(path, layer_name, title, color, kind, size, *, project=project, layers=layers):
            layer = QgsVectorLayer(f'{path}|layername={layer_name}', title, 'ogr')
            assert layer.isValid(), (path, layer_name)
            if layer.renderer() is not None:
                if kind == 'line':
                    symbol = QgsLineSymbol.createSimple({'line_color': color, 'line_width': size})
                elif kind == 'fill':
                    symbol = QgsFillSymbol.createSimple({'color': '255,255,255,0', 'outline_color': color, 'outline_width': size})
                else:
                    symbol = QgsMarkerSymbol.createSimple({'name': kind, 'color': color, 'size': size,
                                                          'outline_color': '#ffffff', 'outline_width': '.15'})
                layer.renderer().setSymbol(symbol)
            project.addMapLayer(layer)
            layers.insert(0, layer)
            return layer
        for layer_name in ('ZNRO', 'ZPM', 'INFRASTRUCTURE', 'CABLE', 'PTECH'):
            kind = 'fill' if layer_name in {'ZNRO', 'ZPM'} else ('circle' if layer_name == 'PTECH' else 'line')
            add(source, layer_name, layer_name, '#bdcbd0' if layer_name != 'CABLE' else '#647c88', kind,
                '.6' if kind == 'circle' else '.18')
        path = root / ('shared_candidates.gpkg' if shared else 'baseline_routes.gpkg')
        drop = add(path, 'SHARED_DROP' if shared else 'BASELINE_DROP',
            '逐户接入候选（端口/许可待核）', '#268b86' if shared else '#9b5ba5', 'line', '.28')
        assert drop.featureCount() == metrics['shared_candidates' if shared else 'baseline_candidates']
        if shared:
            feeder = add(path, 'SHARED_FEEDER', '新增共享馈线（芯数/光学功能待核）', '#c06a23', 'line', '.55')
            box = add(path, 'PROPOSED_BOX', '新增 PBO/FAT 候选（规格/安装待核）', '#e88c20', 'triangle', '3')
            assert box.featureCount() == feeder.featureCount() == metrics['new_device_count']
        add(source, 'BOITE', '原 FAT（保留）', '#263d4d', 'square', '2')
        add(source, 'SITE', '原 SITE/FDT', '#bc2d4e', 'star', '4')
        imb = add(source, 'IMB', 'IMB（原位置）', '#3c74ae', 'circle', '1.4')
        extent = QgsCoordinateTransform(imb.crs(), project.crs(), project).transformBoundingBox(imb.extent())
        extent.scale(1.1)
        project.viewSettings().setDefaultViewExtent(QgsReferencedRectangle(extent, project.crs()))
        project.setFilePathStorage(Qgis.FilePathType.Relative)
        path = root / (name + '.qgz')
        project.setFileName(str(path))
        assert project.write()
        reopened = QgsProject()
        assert reopened.read(str(path))
        invalid = [layer.name() for layer in reopened.mapLayers().values() if not layer.isValid()]
        assert not invalid, invalid
        with zipfile.ZipFile(path) as archive:
            xml = ElementTree.fromstring(archive.read(next(n for n in archive.namelist() if n.endswith('.qgs'))))
            sources = [e.text for e in xml.findall('.//projectlayers/maplayer/datasource')]
            assert sources and all(s and not Path(s.split('|')[0]).is_absolute() and '..' not in Path(s.split('|')[0]).parts for s in sources), sources
        settings = QgsMapSettings()
        settings.setLayers(layers)
        settings.setDestinationCrs(project.crs())
        settings.setExtent(extent)
        settings.setOutputSize(QSize(1800, 1150))
        settings.setBackgroundColor(QColor('white'))
        job = QgsMapRendererParallelJob(settings)
        job.start()
        job.waitForFinished()
        assert job.renderedImage().save(str(root / (name + '_QGIS预览.png')))
        checks.append({'project': path.name, 'qgis_version': Qgis.QGIS_VERSION,
                       'valid_layers': len(reopened.mapLayers()), 'invalid_layers': invalid,
                       'relative_paths': True,
                       'counts': {l.name(): l.featureCount() for l in reopened.mapLayers().values()}})
        # Release render jobs and their layer references before the application.
        # A local QgsApplication otherwise dies first when this function returns.
        del job, settings
        project.clear()
        reopened.clear()
        del add, layers, drop, imb, project, reopened
        if shared:
            del box, feeder
    (root / 'qgis_validation.json').write_text(json.dumps(checks, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(checks, ensure_ascii=False, indent=2), flush=True)
    import gc
    gc.collect()
    QgsProject.instance().clear()
    app.exitQgis()


if __name__ == '__main__':
    main(sys.argv[1])
