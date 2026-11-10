"""Exercise real Qt tab geometry under the installed FiberWeave stylesheet."""
import importlib.util
from pathlib import Path
import os
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QFont
from qgis.PyQt.QtWidgets import QApplication, QToolButton, QWidget

HERE = Path(__file__).parent
spec = importlib.util.spec_from_file_location('tab_layout_under_test', Path(os.environ.get('FIBERWEAVE_TAB_LAYOUT', HERE/'workbench_layout.py')))
layout = importlib.util.module_from_spec(spec)
spec.loader.exec_module(layout)
THEME = Path(os.environ['APPDATA'])/'QGIS/QGIS3/profiles/default/python/plugins/fiberweave/engine/qgis_plugin/cad2gis_design/workbench/theme.py'
theme_spec = importlib.util.spec_from_file_location('tab_theme_under_test', THEME)
theme = importlib.util.module_from_spec(theme_spec)
theme_spec.loader.exec_module(theme)
LABELS = ['对象', '审查', '编辑', '设计', '校核', '交付', 'Agent', '拓扑', '历史设计回查', '影像', '多源通行设计']


class TabNavigationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tabs = layout.AdaptiveTabs()
        self.tabs.setStyleSheet(theme.STYLE)
        for label in LABELS:
            self.tabs.addTab(QWidget(), label)
        self.tabs.resize(720, 420)
        self.tabs.show()
        self.pump()

    def tearDown(self):
        self.tabs.close()
        self.tabs.deleteLater()
        self.pump()

    def pump(self):
        for _ in range(6):
            self.app.processEvents()

    def test_titles_never_elide_or_shrink_below_natural_width(self):
        bar = self.tabs.tabBar()
        self.assertEqual(bar.elideMode(), Qt.ElideNone)
        for index, label in enumerate(LABELS):
            self.assertEqual(self.tabs.tabText(index), label)
            self.assertGreaterEqual(bar.minimumTabSizeHint(index).width(), bar.tabSizeHint(index).width())

    def test_current_title_is_visible_and_arrows_do_not_overlap_corner(self):
        bar = self.tabs.tabBar()
        for width in (320, 520, 720, 1100):
            self.tabs.resize(width, 420)
            for index in (0, len(LABELS)-1, 8, 3, 0):
                self.tabs.setCurrentIndex(index)
                self.pump()
                current = bar.tabRect(index)
                self.assertTrue(bar.rect().contains(current), (width, index, current.getRect(), bar.rect().getRect()))
                for arrow in bar.findChildren(QToolButton):
                    if not arrow.isVisible():
                        continue
                    self.assertFalse(current.intersects(arrow.geometry()), (width, index, arrow.objectName()))
                    self.assertTrue(bar.rect().contains(arrow.geometry()))
                    corner = self.tabs.cornerWidget()
                    self.assertFalse(arrow.rect().translated(arrow.mapTo(self.tabs, arrow.rect().topLeft())).intersects(corner.geometry()))

    def test_both_scroll_arrows_are_usable(self):
        bar = self.tabs.tabBar()
        arrows = {button.arrowType(): button for button in bar.findChildren(QToolButton) if button.isVisible()}
        self.assertIn(Qt.LeftArrow, arrows)
        self.assertIn(Qt.RightArrow, arrows)
        right = arrows[Qt.RightArrow]
        before = bar.tabRect(len(LABELS)-1).x()
        right.click()
        self.pump()
        self.assertLess(bar.tabRect(len(LABELS)-1).x(), before)
        left = arrows[Qt.LeftArrow]
        self.assertTrue(left.isEnabled())
        for _ in range(len(LABELS)+1):
            if not left.isEnabled():
                break
            left.click()
            self.pump()
        self.assertEqual(bar.tabRect(0).left(), 0)

    def test_resizing_keeps_selected_long_title_visible_with_large_font(self):
        self.tabs.setStyleSheet(theme.STYLE+'\nQTabBar { font-size: 24px; }')
        self.tabs.setCurrentIndex(len(LABELS)-1)
        for width in (1100, 720, 520, 900):
            self.tabs.resize(width, 420)
            self.pump()
            bar = self.tabs.tabBar()
            current = bar.tabRect(self.tabs.currentIndex())
            self.assertTrue(bar.rect().contains(current), (width, current.getRect()))
            for arrow in bar.findChildren(QToolButton):
                if arrow.isVisible():
                    self.assertFalse(current.intersects(arrow.geometry()))

    def test_independent_window_restores_the_same_panel(self):
        self.tabs.setCurrentIndex(len(LABELS)-1)
        panel = self.tabs.currentWidget()
        panel.setProperty('retained-user-state', 'unchanged')
        self.tabs.cornerWidget().click()
        self.pump()
        self.assertIs(self.tabs.currentWidget(), panel)
        self.assertIsNot(panel.window(), self.tabs.window())
        panel.window().close()
        self.pump()
        self.assertIs(panel.window(), self.tabs.window())
        self.assertEqual(panel.property('retained-user-state'), 'unchanged')


if __name__ == '__main__':
    unittest.main()
