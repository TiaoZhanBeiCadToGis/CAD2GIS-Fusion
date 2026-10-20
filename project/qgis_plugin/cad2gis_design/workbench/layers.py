"""Only the layers created by this instance participate in selection/cleanup."""
import hashlib
import json

from qgis.PyQt.QtCore import QVariant
from qgis.PyQt.QtGui import QColor
from qgis.PyQt import sip
from qgis.core import (
    QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsFeature,
    QgsFeatureRequest, QgsField, QgsFillSymbol, QgsGeometry, QgsJsonUtils,
    QgsLineSymbol, QgsMarkerSymbol, QgsPalLayerSettings, QgsProject,
    QgsRectangle, QgsTextFormat, QgsVectorLayer, QgsVectorLayerSimpleLabeling,
)


NAMES = {'SITE': '站点', 'BOITE': '接续设备', 'PTECH': '支撑设施', 'IMB': '用户建筑',
         'CABLE': '光缆', 'INFRASTRUCTURE': '承载路径', 'ZPM': '服务区', 'ZNRO': '汇聚区'}


class OwnedLayers:
    def __init__(self, canvas, selection_changed):
        self.canvas = canvas
        self.project = QgsProject.instance()
        self._selection_changed = selection_changed
        self.layers = []
        self._index = {}
        self._guard = False
        self.group = None

    @property
    def layer_ids(self):
        return [layer.id() for layer in self._live_layers()]

    def _live_layers(self):
        return [layer for layer in self.layers if not sip.isdeleted(layer)
                and self.project.mapLayer(layer.id()) is not None]

    @property
    def overlay_count(self):
        # Q1 uses native selected-feature highlighting, no persistent overlay.
        return 0

    def load(self, objects, crs):
        self.clear()
        if not crs:
            return
        coordinate_system = QgsCoordinateReferenceSystem(crs)
        if not coordinate_system.isValid():
            raise ValueError('CRS 无效，不能在地图中定位。')
        grouped = {}
        for record in objects:
            if record.get('geometry') is None:
                continue
            key = (record['object_type'], record['state'], record['geometry']['type'])
            grouped.setdefault(key, []).append(record)
        self.group = self.project.layerTreeRoot().insertGroup(0, 'FiberWeave Q1 · 合成只读场景')
        # Place point layers above lines, lines above polygon context.
        rank = lambda item: 0 if 'Point' in item[0][2] else 1 if 'Line' in item[0][2] else 2
        for (role, state, geometry_type), records in sorted(grouped.items(), key=rank):
            layer = QgsVectorLayer(f'{geometry_type}?crs={crs}',
                f'{NAMES.get(role, role)} · {role}' + (' · 候选' if state == 'CANDIDATE' else ''), 'memory')
            if not layer.isValid():
                raise ValueError(f'无法创建显示图层：{role}')
            provider = layer.dataProvider()
            provider.addAttributes([QgsField('fw_uuid', QVariant.String),
                QgsField('object_type', QVariant.String), QgsField('code', QVariant.String),
                QgsField('state', QVariant.String)])
            layer.updateFields()
            features = []
            for record in records:
                parsed = QgsJsonUtils.stringToFeatureList(json.dumps({
                    'type': 'Feature', 'geometry': record['geometry'], 'properties': {}}))
                if len(parsed) != 1 or parsed[0].geometry().isNull():
                    raise ValueError('无法读取对象几何。')
                feature = QgsFeature(layer.fields())
                feature.setGeometry(parsed[0].geometry())
                feature.setAttributes([record['fw_uuid'], role, record.get('code'), state])
                features.append(feature)
            if not provider.addFeatures(features)[0]:
                raise ValueError('无法创建只读显示对象。')
            layer.updateExtents()
            self._style(layer, role, state)
            layer.setReadOnly(True)
            layer.setCustomProperty('fiberweave/q1_owned', True)
            layer.setCustomProperty('fiberweave/sample_kind', 'SYNTHETIC_TEST')
            self.project.addMapLayer(layer, False)
            self.group.addLayer(layer)
            self.layers.append(layer)
            for feature in layer.getFeatures():
                self._index[str(feature['fw_uuid'])] = (layer, feature.id())
            layer.selectionChanged.connect(self._changed)
        existing = [layer for layer in self.canvas.layers() if layer.id() not in self.layer_ids]
        self.canvas.setLayers(self.layers + existing)
        self.zoom(self._index)

    @staticmethod
    def _style(layer, role, state):
        if layer.geometryType() == 0:
            color = {'SITE': '#174b6b', 'BOITE': '#218c74', 'IMB': '#d46727', 'PTECH': '#64748b'}.get(role, '#247aa8')
            layer.renderer().setSymbol(QgsMarkerSymbol.createSimple({
                'name': 'square' if role == 'SITE' else 'circle', 'color': color,
                'outline_color': '#ffffff', 'outline_width': '0.5', 'size': '4.5'}))
            settings = QgsPalLayerSettings()
            settings.fieldName = 'code'
            text_format = QgsTextFormat()
            text_format.setSize(10)
            text_format.setColor(QColor('#233547'))
            settings.setFormat(text_format)
            layer.setLabeling(QgsVectorLayerSimpleLabeling(settings))
            layer.setLabelsEnabled(True)
        elif layer.geometryType() == 1:
            layer.renderer().setSymbol(QgsLineSymbol.createSimple({
                'line_color': '#cb8a32' if state == 'CANDIDATE' else '#46859e',
                'line_width': '0.65' if role == 'CABLE' else '1.2',
                'line_style': 'dash' if state == 'CANDIDATE' else 'solid'}))
        else:
            layer.renderer().setSymbol(QgsFillSymbol.createSimple({
                'color': '229,240,241,65', 'outline_color': '#9ababe', 'outline_width': '0.3'}))

    def lookup(self, object_uuid):
        return self._index[str(object_uuid)]

    def _changed(self, *_):
        if not self._guard:
            self._selection_changed(sorted(self.selected_uuids()))

    def selected_uuids(self):
        return {str(feature['fw_uuid']) for layer in self._live_layers()
                for feature in layer.selectedFeatures()}

    def select(self, uuids):
        wanted = set(uuids)
        self._guard = True
        try:
            for layer in self._live_layers():
                layer.selectByIds([fid for value, (owner, fid) in self._index.items()
                                   if owner is layer and value in wanted])
        finally:
            self._guard = False

    def _transform(self, layer):
        return QgsCoordinateTransform(layer.crs(), self.canvas.mapSettings().destinationCrs(), self.project)

    def canvas_point(self, object_uuid):
        layer, fid = self.lookup(object_uuid)
        point = layer.getFeature(fid).geometry().centroid().asPoint()
        return self.canvas.getCoordinateTransform().transform(self._transform(layer).transform(point)).toQPointF().toPoint()

    def feature_uuid(self, layer, feature):
        return str(feature['fw_uuid'])

    def hit_test(self, start, end, rectangle):
        transform = self.canvas.getCoordinateTransform()
        first, last = transform.toMapCoordinates(start.x(), start.y()), transform.toMapCoordinates(end.x(), end.y())
        rect = QgsRectangle(first, last)
        if not rectangle:
            rect = QgsRectangle(last.x(), last.y(), last.x(), last.y())
            rect.grow(self.canvas.mapUnitsPerPixel() * 7)
        matches = []
        visible_ids = {layer.id() for layer in self.canvas.layers()}
        for layer in self._live_layers():
            node = self.project.layerTreeRoot().findLayer(layer.id())
            if layer.id() not in visible_ids or node is None or not node.isVisible():
                continue
            area = QgsGeometry.fromRect(rect)
            area.transform(QgsCoordinateTransform(self.canvas.mapSettings().destinationCrs(), layer.crs(), self.project))
            for feature in layer.getFeatures(QgsFeatureRequest().setFilterRect(area.boundingBox())):
                if feature.geometry().intersects(area):
                    value = self.feature_uuid(layer, feature)
                    if value is not None:
                        matches.append((layer.geometryType(), value))
        if not rectangle and matches:
            most_specific = min(kind for kind, _ in matches)
            matches = [item for item in matches if item[0] == most_specific]
        return sorted({value for _, value in matches})

    def zoom(self, uuids):
        extent = None
        for value in uuids:
            if value not in self._index:
                continue
            layer, fid = self._index[value]
            box = self._transform(layer).transformBoundingBox(layer.getFeature(fid).geometry().boundingBox())
            if extent is None:
                extent = QgsRectangle(box)
            else:
                extent.combineExtentWith(box)
        if extent is None:
            return
        if extent.width() == 0 or extent.height() == 0:
            extent.grow(max(self.canvas.mapUnitsPerPixel() * 100, 0.00001))
        extent.scale(1.25)
        self.canvas.setExtent(extent)
        self.canvas.refresh()

    def geometry_fingerprint(self):
        records = sorted((value, bytes(layer.getFeature(fid).geometry().asWkb()).hex())
                         for value, (layer, fid) in self._index.items())
        return hashlib.sha256(json.dumps(records).encode()).hexdigest()

    def clear(self):
        old_layers, self.layers = self.layers, []
        self._index.clear()
        ids = []
        for layer in old_layers:
            # QGIS may already have destroyed layers when project.cleared fires.
            if sip.isdeleted(layer):
                continue
            try:
                layer.selectionChanged.disconnect(self._changed)
            except (TypeError, RuntimeError):
                pass
            ids.append(layer.id())
        self.canvas.setLayers([layer for layer in self.canvas.layers() if layer.id() not in ids])
        self.project.removeMapLayers(ids)
        if self.group is not None and not sip.isdeleted(self.group) and not self.group.children():
            # Users may have moved their own layers (or groups) under ours.
            # Removing a nonempty group would also remove those registry layers.
            self.group.parent().removeChildNode(self.group)
        self.group = None
