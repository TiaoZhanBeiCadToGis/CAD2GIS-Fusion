"""Companion native-coordinate QGIS project; formal delivery remains eight layers."""
import json
from pathlib import Path


def build_source_project(root):
    from qgis.core import (Qgis, QgsProject, QgsVectorLayer, QgsCoordinateReferenceSystem,
        QgsMapSettings, QgsMapRendererParallelJob, QgsPalLayerSettings, QgsVectorLayerSimpleLabeling)
    from qgis.PyQt.QtCore import QSize
    from qgis.PyQt.QtGui import QColor
    root = Path(root).resolve()
    folder = root/'audit/source_cad'
    accounting = json.loads((folder/'source-accounting.json').read_text(encoding='utf8'))
    project = QgsProject()
    project.setFilePathStorage(Qgis.FilePathType.Relative)
    project.setCrs(QgsCoordinateReferenceSystem())
    project.setTitle('Source CAD · native layout coordinates · not georeferenced')
    layouts = sorted({r['layout'] for r in accounting['records']})
    visible = []
    for layout in layouts:
        group = project.layerTreeRoot().addGroup(layout)
        for table in accounting['layers']:
            # This is a frozen evidence snapshot. IMMUTABLE avoids concurrent
            # SQLite WAL connections when several filtered layers share it.
            layer = QgsVectorLayer(str(folder/'source-cad.gpkg')+'|layername='+table+'|option:IMMUTABLE=YES', table+' · '+layout, 'ogr')
            layer.setReadOnly(True)
            layer.setSubsetString('"LAYOUT" = '+"'"+layout.replace("'", "''")+"'")
            if not layer.isValid():
                raise ValueError('Source CAD layer failed to load: '+layer.name())
            if layer.featureCount()==0:
                continue
            layer.setCrs(QgsCoordinateReferenceSystem())
            symbol = layer.renderer().symbol()
            symbol.setColor(QColor('#5c6470' if table=='CAD_LINE' else '#235f94'))
            if table=='CAD_POINT':
                symbol.setSize(.7)
                label = QgsPalLayerSettings(); label.fieldName='TEXT'
                label.limitNumLabels=True; label.maxNumLabels=500
                layer.setLabeling(QgsVectorLayerSimpleLabeling(label)); layer.setLabelsEnabled(True)
            if table=='CAD_POLYGON':
                symbol.setOpacity(.18)
            project.addMapLayer(layer, False); group.addLayer(layer)
            layer.setDisplayExpression('coalesce("TEXT", "BLOCK_NAME", "HANDLE")')
            if layout.casefold()=='model':
                visible.append(layer)
        group.setItemVisibilityChecked(layout.casefold()=='model')
    if not visible:
        visible = list(project.mapLayers().values())
    if visible:
        extent = visible[0].extent()
        for layer in visible[1:]:
            extent.combineExtentWith(layer.extent())
        extent.scale(1.04)
        from qgis.core import QgsReferencedRectangle
        project.viewSettings().setDefaultViewExtent(QgsReferencedRectangle(extent, QgsCoordinateReferenceSystem()))
        settings = QgsMapSettings(); settings.setLayers(visible); settings.setExtent(extent)
        settings.setOutputSize(QSize(1400,900)); settings.setBackgroundColor(QColor('white'))
        render = QgsMapRendererParallelJob(settings); render.start(); render.waitForFinished()
        render.renderedImage().save(str(root/'source-cad-preview.png'))
    if not project.write(str(root/'SourceCAD.qgz')):
        raise ValueError('Could not save SourceCAD.qgz')
    result = dict(layer_count=len(project.mapLayers()), feature_count=sum(l.featureCount() for l in project.mapLayers().values()),
                  expected_features=accounting.get('exported_feature_count', accounting['exported_record_count']),
                  expected_source_occurrences=accounting['exported_record_count'], unsupported=accounting['unsupported_record_count'])
    if result['feature_count'] != result['expected_features']:
        raise ValueError('Source CAD project omitted records while loading')
    project.clear()
    return result
