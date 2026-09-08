"""Native PyQGIS/Qt integration check for the packaged TraceNet review actions.

This uses a minimal iface with real Qt widgets, not full QGIS Desktop acceptance.
Run with python-qgis-ltr.bat and QT_QPA_PLATFORM=offscreen.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--plugin", type=Path, required=True)
    parser.add_argument("--delivery", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    sys.path.insert(0, str(args.plugin.resolve().parent))
    from qgis.core import QgsApplication, QgsCoordinateReferenceSystem, QgsProject
    from qgis.gui import QgsMapCanvas
    from qgis.PyQt.QtGui import QColor, QFont, QFontDatabase
    from qgis.PyQt.QtWidgets import QMainWindow
    import tracenet_cad2gis
    from tracenet_cad2gis.presenter import load_conversion_review

    app = QgsApplication([], True)
    app.initQgis()
    # The Windows offscreen platform may start with an empty font database.
    for font in (Path(str(Path(os.environ.get("WINDIR", "")) / "Fonts/msyh.ttc")), Path(str(Path(os.environ.get("WINDIR", "")) / "Fonts/segoeui.ttf"))):
        if font.is_file():
            QFontDatabase.addApplicationFont(str(font))
    app.setFont(QFont("Microsoft YaHei", 9))
    window = QMainWindow()
    canvas = QgsMapCanvas(window)
    window.setCentralWidget(canvas)
    window.resize(1100, 720)

    class Iface:
        def mainWindow(self): return window
        def mapCanvas(self): return canvas
        def addPluginToMenu(self, name, action): window.menuBar().addAction(action)
        def removePluginMenu(self, name, action): window.menuBar().removeAction(action)
        def addToolBarIcon(self, action): pass
        def removeToolBarIcon(self, action): pass
        def addDockWidget(self, area, dock): window.addDockWidget(area, dock)
        def removeDockWidget(self, dock): window.removeDockWidget(dock)

    project = QgsProject.instance()
    project.setCrs(QgsCoordinateReferenceSystem())
    inputs = list(args.delivery.glob("review/*.gpkg"))
    before = {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in inputs}
    plugin = tracenet_cad2gis.classFactory(Iface())
    plugin.initGui()
    assert plugin.review_action is not None
    payload = {"output_dir": str(args.delivery.resolve())}
    layers = load_conversion_review(payload, plugin.iface)
    assert layers and all(layer.isValid() and layer.readOnly() for layer in layers)
    count = len(project.mapLayers())
    load_conversion_review(payload, plugin.iface)
    assert len(project.mapLayers()) == count
    for layer in layers:
        if layer.renderer() and layer.renderer().symbol():
            layer.renderer().symbol().setColor(QColor("#c86e18"))
    canvas.setCanvasColor(QColor("#f4f4f0"))
    canvas.setLayers(layers)
    window.show()
    canvas.refresh()
    canvas.waitWhileRendering()
    app.processEvents()
    canvas.grab().save(str(args.output / "conversion-review.png"))
    plugin.show_review()
    assert plugin.review_plugin.dock is not None
    app.processEvents()
    window.grab().save(str(args.output / "integrated-review.png"))
    plugin.unload()
    assert plugin.provider is None and plugin.review_plugin is None
    assert before == {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in inputs}
    result = {"status": "PASS", "scope": "NATIVE_QGIS_QT_MINIMAL_IFACE",
              "review_layers": [{"name": layer.name(), "count": layer.featureCount(),
                                 "read_only": layer.readOnly()} for layer in layers],
              "review_files_unchanged": True, "packaged_design_action": True}
    (args.output / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False))
    canvas.stopRendering()
    canvas.setLayers([])
    project.clear()
    window.close()
    app.processEvents()


if __name__ == "__main__":
    main()
