from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor
from qgis.core import QgsGeometry, QgsRectangle, QgsWkbTypes
from qgis.gui import QgsMapTool, QgsRubberBand


class InspectMapTool(QgsMapTool):
    """Click/rectangle selection. The host owns selected IDs and permissions."""

    def __init__(self, canvas, select, cancel, deactivated):
        super().__init__(canvas)
        self.setCursor(Qt.CrossCursor)
        self._select = select
        self._cancel = cancel
        self._deactivated = deactivated
        self._start = None
        self._band = None

    def canvasPressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._start = event.pos()

    def canvasMoveEvent(self, event):
        if self._start is None or (event.pos() - self._start).manhattanLength() < 5:
            return
        if self._band is None:
            self._band = QgsRubberBand(self.canvas(), QgsWkbTypes.PolygonGeometry)
            self._band.setColor(QColor(30, 125, 180, 70))
            self._band.setWidth(1)
        rect = QgsRectangle(self.toMapCoordinates(self._start), self.toMapCoordinates(event.pos()))
        self._band.setToGeometry(QgsGeometry.fromRect(rect), None)

    def canvasReleaseEvent(self, event):
        if event.button() != Qt.LeftButton or self._start is None:
            return
        start = self._start
        self.clean()
        self._select(start, event.pos(), (event.pos() - start).manhattanLength() >= 5)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.clean()
            self._cancel()
            event.accept()
        else:
            super().keyPressEvent(event)

    def clean(self):
        self._start = None
        if self._band is not None:
            self.canvas().scene().removeItem(self._band)
            self._band = None

    def deactivate(self):
        self.clean()
        super().deactivate()
        self._deactivated()
