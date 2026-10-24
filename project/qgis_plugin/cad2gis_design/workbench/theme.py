"""Light paper colours and serif typography, scoped to FiberWeave widgets only."""
from pathlib import Path

from qgis.PyQt.QtCore import QEvent, QObject, QRect, Qt
from qgis.PyQt.QtGui import QColor, QFont, QPalette, QPainter
from qgis.PyQt.QtWidgets import (QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit,
    QSizePolicy, QStyle, QStyleOption, QTextEdit, QToolButton, QWidget)


STYLE = '''
QWidget { background: #f8fafb; color: #142a33; font-family: "Times New Roman", "Noto Serif SC", "SimSun"; font-size: 16px; }
QDockWidget::title { background: #f0f4f5; color: #142a33; padding: 9px; }
QLabel, QCheckBox, QRadioButton { background: transparent; }
QLabel[role="heading"] { color: #142a33; font-size: 27px; font-weight: 600; }
QLabel[role="muted"] { color: #52666e; }
QLabel[role="status"] { background: #eef4f4; color: #27434a; border: 1px solid #d3dfe2; border-radius: 8px; padding: 10px; }
QLabel[tone="error"] { background: #fff0ed; color: #9e352c; border-color: #d99d96; }
QLabel[tone="success"] { background: #edf7f2; color: #22644e; border-color: #a5cbbd; }
QGroupBox { background: #ffffff; border: 1px solid #d3dfe2; border-radius: 10px; margin-top: 19px; padding: 16px 12px 12px; font-size: 18px; }
QGroupBox::title { subcontrol-origin: margin; left: 14px; padding: 0 7px; color: #176a64; }
QGroupBox QWidget { background: transparent; }
QLineEdit, QComboBox, QAbstractSpinBox, QPlainTextEdit, QTextEdit, QTextBrowser, QAbstractItemView {
 background: #ffffff; color: #142a33; border: 1px solid #bacbd0; border-radius: 6px;
 padding: 7px; selection-background-color: #d4e8e5; selection-color: #142a33; }
QLineEdit:focus, QComboBox:focus, QAbstractSpinBox:focus, QPlainTextEdit:focus, QAbstractItemView:focus { border-color: #176a64; }
QLineEdit:disabled, QComboBox:disabled, QAbstractSpinBox:disabled { color: #71838a; border-color: #d3dfe2; background: #f1f4f5; }
QComboBox QAbstractItemView { background: #edf3f4; color: #142a33; selection-background-color: #d8e9e6; }
QComboBox::drop-down { width: 22px; border: 0; }
QPushButton, QToolButton { min-height: 25px; padding: 7px 12px; border: 1px solid #c2d1d5; border-radius: 7px; background: #edf2f3; color: #142a33; }
QPushButton:hover, QToolButton:hover { background: #e0eaec; border-color: #176a64; }
QPushButton:focus, QToolButton:focus { border: 2px solid #176a64; padding: 6px 11px; }
QPushButton:pressed, QToolButton:pressed { background: #d1e0e3; }
QPushButton[role="primary"] { background: #176a64; color: #ffffff; border-color: #176a64; }
QPushButton[role="primary"]:hover { background: #12564f; }
QPushButton:disabled, QPushButton[role="primary"]:disabled, QToolButton:disabled { color: #71838a; background: #eef2f3; border-color: #d3dfe2; }
QToolButton { padding: 4px; min-width: 25px; }
QToolBar { border: 0; spacing: 4px; background: #f3f6f7; }
QCheckBox, QRadioButton { spacing: 8px; }
QCheckBox::indicator, QRadioButton::indicator { width: 16px; height: 16px; border: 1px solid #9dafb6; border-radius: 3px; background: #ffffff; }
QCheckBox::indicator:checked, QRadioButton::indicator:checked { background: #176a64; border: 3px solid #ffffff; }
QCheckBox::indicator:disabled { border-color: #c9d6da; background: #eef2f3; }
QRadioButton::indicator { border-radius: 8px; }
QTabWidget::pane { border: 1px solid #e0e8eb; border-radius: 8px; padding: 3px; }
QTabBar::tab { padding: 9px 10px; background: #f3f6f7; color: #52666e; border-bottom: 2px solid #d3dfe2; }
QTabBar::tab:hover { background: #edf3f4; color: #142a33; }
QTabBar::tab:selected { color: #142a33; background: #e9eff1; border-bottom-color: #176a64; }
QHeaderView { background: #f1f5f6; border: 0; border-radius: 0; padding: 0; }
QHeaderView::section { background: #f1f5f6; color: #27434a; border: 0; border-bottom: 1px solid #d3dfe2; padding: 7px; }
QTableCornerButton::section { background: #f1f5f6; border: 0; }
QAbstractItemView::item { padding: 4px; }
QAbstractItemView::item:selected { background: #d8e9e6; color: #142a33; }
QTableWidget { gridline-color: #d3dfe2; padding: 0; }
QProgressBar { min-height: 18px; border: 1px solid #c9d6da; border-radius: 5px; background: #ffffff; color: #142a33; text-align: center; }
QProgressBar::chunk { background: #176a64; border-radius: 4px; }
QScrollArea { border: 0; background: #f8fafb; }
QScrollBar:vertical { background: #f3f6f7; width: 12px; margin: 0; }
QScrollBar:horizontal { background: #f3f6f7; height: 12px; margin: 0; }
QScrollBar::handle:vertical { background: #a6b9bf; border-radius: 5px; min-height: 30px; }
QScrollBar::handle:horizontal { background: #a6b9bf; border-radius: 5px; min-width: 30px; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QSplitter::handle { background: #e0e8eb; }
QToolTip { background: #f1f5f6; color: #142a33; border: 1px solid #9dafb6; padding: 6px; }
'''
_ICONS = Path(__file__).with_name('icons').as_posix()
STYLE += '\nQComboBox::down-arrow { image: url("' + _ICONS + '/chevron-down.svg"); width: 12px; height: 12px; }'
STYLE += '\nQSpinBox::down-arrow, QDoubleSpinBox::down-arrow { image: url("' + _ICONS + '/chevron-down.svg"); width: 10px; height: 10px; }'
STYLE += '\nQSpinBox::up-arrow, QDoubleSpinBox::up-arrow { image: url("' + _ICONS + '/chevron-up.svg"); width: 10px; height: 10px; }'


class _FieldPalette(QObject):
    def eventFilter(self, watched, event):
        if event.type() == QEvent.Show:
            # Qt 5 derives a translucent placeholder after stylesheet polishing.
            # Restore the same opaque secondary ink used by the website.
            for field in watched.findChildren((QLineEdit, QPlainTextEdit, QTextEdit)):
                field.ensurePolished()
                palette = field.palette()
                palette.setColor(QPalette.PlaceholderText, QColor('#52666e'))
                field.setPalette(palette)
        return False


def apply_theme(widget):
    """Also set palette roles that Qt stylesheets do not cover (placeholder text)."""
    palette = widget.palette()
    for role, colour in ((QPalette.Window, '#f8fafb'), (QPalette.Base, '#ffffff'),
                         (QPalette.AlternateBase, '#f2f6f7'), (QPalette.Text, '#142a33'),
                         (QPalette.WindowText, '#142a33'), (QPalette.ButtonText, '#142a33'),
                         (QPalette.Button, '#edf2f3'), (QPalette.Highlight, '#d4e8e5'),
                         (QPalette.HighlightedText, '#142a33'), (QPalette.Link, '#176a64'),
                         (QPalette.PlaceholderText, '#52666e')):
        palette.setColor(role, QColor(colour))
    palette.setColor(QPalette.Disabled, QPalette.Text, QColor('#71838a'))
    palette.setColor(QPalette.Disabled, QPalette.ButtonText, QColor('#71838a'))
    widget.setPalette(palette)
    font = QFont('Times New Roman', 12)
    font.setFamilies(['Times New Roman', 'Noto Serif SC', 'SimSun'])
    widget.setFont(font)
    widget.setStyleSheet(STYLE)
    widget._fiberweave_field_palette = _FieldPalette(widget)
    widget.installEventFilter(widget._fiberweave_field_palette)


def set_role(widget, role, tone=None):
    widget.setProperty('role', role)
    if tone is not None:
        widget.setProperty('tone', tone)
    widget.style().unpolish(widget)
    widget.style().polish(widget)


class _DockTitleBar(QWidget):
    def paintEvent(self, event):
        # A custom QWidget must paint PE_Widget for its stylesheet background.
        option = QStyleOption()
        option.initFrom(self)
        painter = QPainter(self)
        self.style().drawPrimitive(QStyle.PE_Widget, option, painter, self)

    def _fit_title(self):
        if hasattr(self, 'label'):
            rect = self.label.fontMetrics().boundingRect(
                QRect(0, 0, max(80, self.width() - 90), 10000),
                Qt.TextWordWrap, self.label.text())
            height = max(32, rect.height() + 10)
            if self.height() != height:
                self.setFixedHeight(height)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_title()

    def showEvent(self, event):
        super().showEvent(event)
        self._fit_title()


def install_dock_title(dock):
    """Let Qt lay out the full title instead of clipping styled native chrome."""
    titlebar = _DockTitleBar(dock)
    titlebar.setObjectName('FiberWeaveDockTitle')
    row = QHBoxLayout(titlebar)
    row.setContentsMargins(12, 3, 6, 3)
    row.setSpacing(6)
    label = QLabel(dock.windowTitle(), titlebar)
    titlebar.label = label
    label.setObjectName('FiberWeaveDockTitleText')
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
    label.setAttribute(Qt.WA_TransparentForMouseEvents)
    row.addWidget(label, 1)
    for name, tooltip, icon, callback in (
            ('float', '浮动 / 停靠面板', QStyle.SP_TitleBarNormalButton,
             lambda: dock.setFloating(not dock.isFloating())),
            ('close', '关闭面板', QStyle.SP_TitleBarCloseButton, dock.close)):
        button = QToolButton(titlebar)
        button.setObjectName('FiberWeaveDock_' + name)
        button.setIcon(dock.style().standardIcon(icon))
        button.setToolTip(tooltip)
        button.setAccessibleName(tooltip)
        button.clicked.connect(callback)
        row.addWidget(button, 0, Qt.AlignTop)
    titlebar.setStyleSheet('''
        QWidget#FiberWeaveDockTitle { background: #f0f4f5; }
        QLabel#FiberWeaveDockTitleText { font-size: 16px; padding: 0; color: #142a33; background: transparent; }
        QToolButton { padding: 2px; min-width: 22px; min-height: 22px; border: 0; background: transparent; }
        QToolButton:hover { background: #e0eaec; }
    ''')
    dock.windowTitleChanged.connect(label.setText)
    dock.windowTitleChanged.connect(titlebar._fit_title)
    dock.setTitleBarWidget(titlebar)
    return label
