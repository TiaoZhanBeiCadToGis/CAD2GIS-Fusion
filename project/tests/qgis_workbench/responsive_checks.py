"""Resize the real conversion form; ensure content fits, not only hidden bars."""
from pathlib import Path
from unittest.mock import patch


def run(output):
    from qgis.PyQt.QtCore import Qt
    from qgis.PyQt.QtTest import QTest
    from qgis.PyQt.QtWidgets import QMainWindow, QLabel, QPushButton
    from qgis_plugin.tracenet_cad2gis.dialog import TraceNetDialog
    from qgis_plugin.tracenet_cad2gis.responsive import PathEdit
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    window = QMainWindow()
    class Interface:
        def mainWindow(self):
            return window
    with patch.object(TraceNetDialog, '_inspect_input'), patch.object(TraceNetDialog, '_refresh_models'):
        dialog = TraceNetDialog(Interface())
    path = 'D:/FiberWeave/输入图纸/APD - DUSUN MENARA DAN PUSAT HUTABOHU GORONTALO.dwg'
    dialog.input_edit.setText(path)
    dialog.crs_note.setText('DXF GEODATA 明确声明 EPSG:3857 (WGS84.PseudoMercator)；坐标已声明投影网格。\n地区线索：HUTABOHU, LIMBOTO BARAT, GORONTALO REGENCY, GORONTALO 96218。存在 OLE 内容，其表格或图像内容不能仅靠几何转换核验。')
    dialog.show()
    results = []
    for width in (560, 860, 1200, 560):
        dialog.resize(width, 780)
        QTest.qWait(150)
        scroll = dialog.settings_scroll
        content = scroll.widget()
        assert dialog.width() == width, (width, dialog.width())
        assert content.width() <= scroll.viewport().width(), (width, content.width(), scroll.viewport().width())
        assert scroll.horizontalScrollBar().maximum() == 0
        for edit in content.findChildren(PathEdit):
            assert edit.horizontalScrollBar().maximum() == 0
            assert edit.verticalScrollBar().maximum() == 0, (width, edit.text(), edit.height())
        for widget in content.findChildren(QPushButton):
            if not widget.isVisible():
                continue
            left = widget.mapTo(content, widget.rect().topLeft()).x()
            assert left >= 0 and left + widget.width() <= content.width(), (width, widget.text(), left, widget.width())
        assert dialog.input_edit.text() == path
        results.append({'width': width, 'viewport': scroll.viewport().width(), 'content': content.width(), 'path_height': dialog.input_edit.height()})
        dialog.grab().save(str(output / f'conversion-{width}.png'))
    assert results[0]['path_height'] > results[2]['path_height'], results
    assert results[0]['path_height'] == results[3]['path_height'], results
    QTest.keyClick(dialog.input_edit, Qt.Key_Return)
    assert dialog.input_edit.text() == path
    dialog.close()
    dialog.deleteLater()
    return {'status': 'PASS', 'checks': 22, 'sizes': results}
