"""Map-first point, route and area drawing with QGIS snapping feedback."""
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor
from qgis.core import QgsGeometry, QgsPointXY, QgsWkbTypes
from qgis.gui import QgsMapTool, QgsRubberBand, QgsSnapIndicator


class DrawGeometryTool(QgsMapTool):
    def __init__(self, canvas, layer, accept, cancel, hint):
        super().__init__(canvas)
        self.layer, self.accept, self.cancel, self.hint = layer, accept, cancel, hint
        self.points = []
        self.kind = layer.geometryType()
        self.band = QgsRubberBand(canvas, self.kind)
        self.band.setColor(QColor(22, 141, 164, 90))
        self.band.setStrokeColor(QColor('#168da4'))
        self.band.setWidth(2)
        self.indicator = QgsSnapIndicator(canvas)
        self.setCursor(Qt.CrossCursor)

    def _point(self, event):
        match = self.canvas().snappingUtils().snapToMap(event.pos())
        self.indicator.setMatch(match)
        self.hint('已吸附到现有顶点/线段' if match.isValid() else '自由绘制 · 左键落点，右键/Enter 完成，Esc 取消')
        return QgsPointXY(match.point() if match.isValid() else self.toMapCoordinates(event.pos()))

    def canvasReleaseEvent(self, event):
        if event.button() == Qt.RightButton:
            self.finish()
        elif event.button() == Qt.LeftButton:
            point = self._point(event)
            if not self.points or point != self.points[-1]:
                self.points.append(point)
            if self.kind == QgsWkbTypes.PointGeometry:
                self.finish()
            else:
                self._paint()

    def canvasMoveEvent(self, event):
        point = self._point(event)
        self._paint(point)

    def _paint(self, hover=None):
        self.band.reset(self.kind)
        for point in self.points + ([hover] if hover is not None else []):
            self.band.addPoint(point)

    def finish(self):
        required = {QgsWkbTypes.PointGeometry: 1, QgsWkbTypes.LineGeometry: 2, QgsWkbTypes.PolygonGeometry: 3}[self.kind]
        if len(self.points) < required:
            self.hint(f'至少需要 {required} 个不同点；Esc 可取消。')
            return
        points = [self.toLayerCoordinates(self.layer, point) for point in self.points]
        geometry = (QgsGeometry.fromPointXY(points[0]) if self.kind == QgsWkbTypes.PointGeometry else
                    QgsGeometry.fromPolylineXY(points) if self.kind == QgsWkbTypes.LineGeometry else
                    QgsGeometry.fromPolygonXY([points + [points[0]]]))
        if self.accept(geometry):
            self.points.clear()
            self.band.reset(self.kind)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.cancel()
        elif event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.finish()
        elif event.key() in (Qt.Key_Backspace, Qt.Key_Delete) and self.points:
            self.points.pop()
            self._paint()
        else:
            super().keyPressEvent(event)

    def deactivate(self):
        self.points.clear()
        self.band.reset(self.kind)
        self.indicator.setVisible(False)
        super().deactivate()

    def dispose(self):
        self.deactivate()
        self.canvas().scene().removeItem(self.band)
        self.indicator.setVisible(False)
