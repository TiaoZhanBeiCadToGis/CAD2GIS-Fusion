"""A compact guide on the real QGIS canvas, using existing workbench actions."""
from qgis.PyQt.QtCore import QEvent, QTimer
from qgis.PyQt.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget
from .theme import STYLE, apply_theme


class MapGuide(QFrame):
    def __init__(self, workbench):
        super().__init__(workbench.canvas)
        self.workbench = workbench
        self.setObjectName('FiberWeaveMapGuide')
        apply_theme(self)
        self.setStyleSheet(STYLE + '\n#FiberWeaveMapGuide {background:#ffffff; border:1px solid #c2d1d5; border-radius:12px;}')
        layout = QVBoxLayout(self)
        title = QHBoxLayout()
        title.addWidget(QLabel('下一步怎么做'), 1)
        self.toggle = QPushButton('收起')
        self.toggle.clicked.connect(self._toggle)
        title.addWidget(self.toggle)
        layout.addLayout(title)
        self.body = QWidget()
        body = QVBoxLayout(self.body)
        body.setContentsMargins(0, 4, 0, 0)
        self.tip = QLabel()
        self.tip.setWordWrap(True)
        body.addWidget(self.tip)
        self.buttons = {}
        for key, label, callback in (
            ('select', '选择地图对象', lambda: workbench.actions['select'].trigger()),
            ('extent', '缩放至全图', lambda: workbench.actions['extent'].trigger()),
            ('locate', '定位选中对象', lambda: workbench.layers.zoom(workbench.selected)),
            ('evidence', '查看原图依据', workbench.agent.open_evidence),
            ('agent', '请 Agent 分析问题', workbench.show_agent),
        ):
            button = QPushButton(label)
            button.clicked.connect(callback)
            body.addWidget(button)
            self.buttons[key] = button
        layout.addWidget(self.body)
        workbench.canvas.installEventFilter(self)
        workbench.selectionContextChanged.connect(self.refresh)
        self.refresh()
        self.show()

    def _toggle(self):
        self.body.setVisible(not self.body.isVisible())
        self.toggle.setText('收起' if self.body.isVisible() else '操作指引')
        self._position()

    def refresh(self, *_):
        wb = self.workbench
        ready = wb.ready and not wb.busy
        selected = len(wb.selected)
        self.tip.setText(f'已选择 {selected} 个对象。先核对原图依据，再分析问题或调整方案。' if selected
            else '点击对象，查看属性、连接关系和原图依据。' if ready else '先转换 CAD 或打开 FiberWeave 成果工程。')
        for key, button in self.buttons.items():
            button.setEnabled(ready and (bool(selected) if key in {'locate', 'evidence'} else True))
        for key in ('select', 'extent'):
            self.buttons[key].setEnabled(ready and wb.actions[key].isEnabled())
        self._position()

    def _position(self):
        canvas = self.workbench.canvas
        self.setFixedWidth(min(280, max(190, canvas.width() - 32)))
        self.adjustSize()
        self.move(max(8, canvas.width() - self.width() - 18), max(8, canvas.height() - self.height() - 30))
        self.raise_()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Resize:
            QTimer.singleShot(0, self._position)
        return super().eventFilter(watched, event)

    def dispose(self):
        self.workbench.canvas.removeEventFilter(self)
        self.workbench.selectionContextChanged.disconnect(self.refresh)
        self.hide()
        self.deleteLater()
