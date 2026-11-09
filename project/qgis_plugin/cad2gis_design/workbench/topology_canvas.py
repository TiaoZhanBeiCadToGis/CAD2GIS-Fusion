"""Native diagram items; changing their layout never edits GIS features."""
from collections import defaultdict
from html import escape

from qgis.PyQt.QtCore import Qt, QRectF, pyqtSignal
from qgis.PyQt.QtGui import (QBrush, QColor, QFont, QFontMetricsF, QPainter,
                            QPainterPath, QPainterPathStroker, QPen)
from qgis.PyQt.QtWidgets import (QGraphicsItem, QGraphicsPathItem, QGraphicsRectItem,
                                QGraphicsScene, QGraphicsSimpleTextItem, QGraphicsView,
                                QStyle)


COLORS = {'SITE': '#225b78', 'BOITE': '#147d75', 'IMB': '#9c6230', 'PTECH': '#66777f',
          'CABLE': '#247d8d', 'INFRASTRUCTURE': '#54875b'}
CARRIER_COLORS = {'SOUTERRAIN': '#54875b', 'COLONNE MONTANTE': '#a4659e',
                  'AERIEN': '#9a703b', 'AÉRIEN': '#9a703b', 'FACADE': '#4d8c8f', 'FAÇADE': '#4d8c8f'}


class _Node(QGraphicsRectItem):
    def __init__(self, row, font, verified):
        super().__init__(QRectF(0, 0, 180, 58))
        self.links = []
        self.color = QColor(CARRIER_COLORS.get(row.get('carrier_type'), '#7f8690') if row['role'] == 'INFRASTRUCTURE' else COLORS.get(row['role'], '#64748b'))
        self.verified = verified and not row.get('virtual')
        self.setFlags(QGraphicsItem.ItemIsSelectable | QGraphicsItem.ItemIsMovable |
                      QGraphicsItem.ItemSendsGeometryChanges)
        if row.get('virtual'):
            self.setFlag(QGraphicsItem.ItemIsSelectable, False)
        self.setData(0, row['id'])
        self.setData(1, 'node')
        self.setZValue(1)
        self.setToolTip(escape(row['role'] + ' · ' + row['label']) +
                        ('<br>含未采用候选' if row.get('candidate_ids') else ''))
        text_font = QFont(font)
        text_font.setPointSizeF(9)
        heading = row.get('header', row['role']) + (' · 候选' if row.get('candidate_ids') else '')
        header = QGraphicsSimpleTextItem(QFontMetricsF(text_font).elidedText(heading, Qt.ElideRight, 158), self)
        header.setFont(text_font)
        header.setBrush(self.color)
        header.setPos(10, 6)
        header.setAcceptedMouseButtons(Qt.NoButton)
        text_font.setPointSizeF(10)
        label = QGraphicsSimpleTextItem(QFontMetricsF(text_font).elidedText(row['label'], Qt.ElideRight, 158), self)
        label.setFont(text_font)
        label.setPos(10, 29)
        label.setBrush(QColor('#263b44'))
        label.setAcceptedMouseButtons(Qt.NoButton)

    def paint(self, painter, option, widget=None):
        selected = bool(option.state & QStyle.State_Selected)
        color = QColor('#b77725') if not self.verified else self.color
        painter.setPen(QPen(color, 2.5 if selected else 1.3,
                            Qt.SolidLine if selected or self.verified else Qt.DashLine))
        painter.setBrush(QBrush(QColor('#e2f1ef') if selected else QColor('#f8fbfc')))
        painter.drawRoundedRect(self.rect(), 7, 7)

    def itemChange(self, change, value):
        if change == QGraphicsItem.ItemPositionHasChanged:
            for edge in self.links:
                edge.update_path()
        return super().itemChange(change, value)


class _Edge(QGraphicsPathItem):
    def __init__(self, row, source, target, offset, font):
        super().__init__()
        self.links = []
        self.source, self.target, self.offset = source, target, offset
        self.color = QColor('#d58226' if row.get('state') in ('CANDIDATE', 'SUGGESTED', 'UNRESOLVED') else
                            CARRIER_COLORS.get(row.get('carrier_type'), '#7f8690') if row.get('kind') == 'INFRASTRUCTURE' else
                            {'SERVICE': '#8866a9', 'MOUNT': '#8b6a42', 'CARRIER_USE': '#657a8b'}.get(row.get('kind'), '#247d8d'))
        style = Qt.SolidLine if row.get('kind') == 'CABLE' and row.get('state') not in ('CANDIDATE', 'DECLARED') else Qt.DashLine
        self.setPen(QPen(self.color, 1.8, style))
        self.setFlag(QGraphicsItem.ItemIsSelectable, True)
        self.setData(0, row['id'] if row.get('state') == 'CANDIDATE' else row.get('object_id') or row['id'])
        self.setData(1, 'edge')
        self.setData(2, row['id'])
        self.setZValue(-1)
        self.setToolTip(escape(row.get('label', row['id'])) + '<br>' + escape(str(row.get('evidence', ''))))
        self.label = QGraphicsSimpleTextItem(self)
        label_font = QFont(font)
        label_font.setPointSizeF(8)
        self.label.setFont(label_font)
        self.label.setBrush(self.color)
        self.label.setText(QFontMetricsF(label_font).elidedText(row.get('label', row['id']), Qt.ElideRight, 210))
        self.label.setAcceptedMouseButtons(Qt.NoButton)
        source.links.append(self)
        target.links.append(self)
        self.update_path()

    def update_path(self):
        start = self.source.pos() + self.source.rect().center()
        end = self.target.pos() + self.target.rect().center()
        path = QPainterPath(start)
        if end.x() > start.x():
            start.setX(start.x() + 90)
            end.setX(end.x() - 90)
            path = QPainterPath(start)
            bend = max(45, abs(end.x() - start.x()) / 2)
            path.cubicTo(start.x() + bend, start.y() + self.offset,
                         end.x() - bend, end.y() + self.offset, end.x(), end.y())
        else:
            rise = min(start.y(), end.y()) - 80 + self.offset
            path.cubicTo(start.x() + 100, rise, end.x() - 100, rise, end.x(), end.y())
        self.setPath(path)
        middle = path.pointAtPercent(.5)
        self.label.setPos(middle.x() - self.label.boundingRect().width() / 2, middle.y() - 19)
        for relation in self.links:
            relation.update_path()

    def shape(self):
        stroker = QPainterPathStroker()
        stroker.setWidth(12)
        return stroker.createStroke(self.path())

    def paint(self, painter, option, widget=None):
        pen = QPen(self.pen())
        if option.state & QStyle.State_Selected:
            pen.setWidthF(3.4)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(self.path())


class _Association(_Edge):
    """A membership connector between line assets, outside device connectivity."""
    def __init__(self, row, source, target, offset, font):
        super().__init__(row, source, target, offset, font)
        self.setData(1, 'association')
        self.setZValue(-2)

    def update_path(self):
        start = self.source.path().pointAtPercent(.5)
        end = self.target.path().pointAtPercent(.5)
        path = QPainterPath(start)
        bend = 35 + self.offset
        path.cubicTo(start.x() + bend, start.y() - 45,
                     end.x() + bend, end.y() + 45, end.x(), end.y())
        self.setPath(path)
        middle = path.pointAtPercent(.5)
        self.label.setPos(middle.x() + 5, middle.y() - 15)


class TopologyCanvas(QGraphicsView):
    objectsSelected = pyqtSignal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setScene(QGraphicsScene(self))
        self.setRenderHint(QPainter.Antialiasing)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setBackgroundBrush(QColor('#ffffff'))
        self.setMinimumHeight(230)
        self._guard = False
        self._items = defaultdict(list)
        self.scene().selectionChanged.connect(self._selected)

    def set_view(self, view, positions):
        self._guard = True
        try:
            self.scene().clear()
            self._items.clear()
            nodes = {}
            for row in view['nodes']:
                item = _Node(row, self.font(), view['verified'])
                item.setPos(*positions[row['id']])
                self.scene().addItem(item)
                nodes[row['id']] = item
                self._items[row['id']].append(item)
            groups = defaultdict(list)
            assets = defaultdict(list)
            for row in view['edges'] + view.get('candidate_edges', []) + view.get('pending_edges', []) + view.get('suggestion_edges', []):
                if row['source'] in nodes and row['target'] in nodes:
                    groups[tuple(sorted((row['source'], row['target'])))].append(row)
            for rows in groups.values():
                for index, row in enumerate(sorted(rows, key=lambda e: e['id'])):
                    offset = (index - (len(rows) - 1) / 2) * 28
                    item = _Edge(row, nodes[row['source']], nodes[row['target']], offset, self.font())
                    self.scene().addItem(item)
                    self._items[item.data(0)].append(item)
                    assets[row.get('object_id')].append(item)
            for row in view.get('association_overlays', []):
                sources, targets = assets.get(row['source'], []), assets.get(row['target'], [])
                if sources and targets:
                    item = _Association(row, sources[0], targets[0], 0, self.font())
                    self.scene().addItem(item)
                    self._items[item.data(0)].append(item)
            self.scene().setSceneRect(self.scene().itemsBoundingRect().adjusted(-40, -40, 40, 40))
            self.fit_view()
        finally:
            self._guard = False

    def select_objects(self, identities):
        self._guard = True
        try:
            self.scene().clearSelection()
            for identity in identities:
                for item in self._items.get(identity, []):
                    item.setSelected(True)
        finally:
            self._guard = False

    def fit_view(self):
        if self.scene().items():
            bounds = self.scene().itemsBoundingRect().adjusted(-25, -25, 25, 25)
            self.fitInView(bounds, Qt.KeepAspectRatio)
            current = self.transform().m11()
            if current > 1.5:
                self.scale(1.5 / current, 1.5 / current)
                self.centerOn(bounds.center())

    def _selected(self):
        if not self._guard:
            self.objectsSelected.emit(sorted({i.data(0) for i in self.scene().selectedItems() if i.data(0)}))

    def wheelEvent(self, event):
        current = self.transform().m11()
        target = min(4, max(.08, current * (1.18 if event.angleDelta().y() > 0 else 1 / 1.18)))
        if current:
            self.scale(target / current, target / current)
        event.accept()
