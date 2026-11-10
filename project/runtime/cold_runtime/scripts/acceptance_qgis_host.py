"""Execute the real plugin dialog/task/worker/presenter in native PyQGIS/Qt.

Uses an isolated minimal iface, not a user's open QGIS project. Run with the
QGIS Python launcher and QT_QPA_PLATFORM=offscreen for repeatable acceptance.
"""
import argparse
import json
import sys
import time
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--plugin", type=Path, required=True)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--enable-llm", action="store_true")
    parser.add_argument("--llm-provider", choices=("ollama", "api"), default="ollama")
    parser.add_argument("--llm-model")
    parser.add_argument("--require-model-success", action="store_true",
                        help="Require successful inference, not only successful rules conversion")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(args.plugin.resolve().parent))
    from qgis.core import QgsApplication, QgsProject
    from qgis.gui import QgsMapCanvas, QgsLayerTreeMapCanvasBridge
    from qgis.PyQt.QtCore import QTimer
    from qgis.PyQt.QtWidgets import QMainWindow
    from tracenet_cad2gis.dialog import TraceNetDialog

    app = QgsApplication([], True)
    app.setOrganizationName("FiberWeaveAcceptance")
    app.setApplicationName("IsolatedHostTest")
    app.initQgis()
    window = QMainWindow()
    canvas = QgsMapCanvas(window)
    bridge = QgsLayerTreeMapCanvasBridge(QgsProject.instance().layerTreeRoot(), canvas)
    window.setCentralWidget(canvas)
    window.resize(1280, 900)

    class Iface:
        def mainWindow(self): return window
        def mapCanvas(self): return canvas

    dialog = TraceNetDialog(Iface())
    dialog.engine_edit.setText(str(args.plugin.resolve() / "engine"))
    dialog.python_edit.setText(sys.executable)
    dialog.input_edit.setText(str(args.input.resolve()))
    dialog.profile_edit.clear()
    dialog.source_epsg.clear()
    dialog.target_epsg.clear()
    dialog.output_edit.setText(str(args.output.resolve() / "delivery"))
    dialog.basemap_combo.setCurrentIndex(dialog.basemap_combo.findData("off"))
    dialog.llm_check.setChecked(args.enable_llm)
    dialog.provider_combo.setCurrentIndex(dialog.provider_combo.findData(args.llm_provider))
    if args.llm_model:
        dialog.api_model.setEditText(args.llm_model)
    dialog.resize(1100, 960)
    window.show()
    dialog.show()
    started = time.perf_counter()
    result = {}

    def finish():
        if dialog.last_result is not None:
            result.update(status="passed", scope="NATIVE_QGIS_QT_MINIMAL_IFACE",
                          seconds=time.perf_counter()-started,
                          result=dialog.last_result, presentation=dialog.last_presentation)
            if args.require_model_success:
                audit = dialog.last_result.get("stats", {}).get("llm_context", {})
                if not audit.get("enabled") or not audit.get("api_requests") or audit.get("failures"):
                    result.update(status="failed", reason="MODEL_INFERENCE_NOT_CONFIRMED")
            canvas.refresh()
            canvas.waitWhileRendering()
            canvas.grab().save(str(args.output / "map.png"))
            dialog.grab().save(str(args.output / "plugin.png"))
        elif time.perf_counter()-started < 600 and not dialog.run_button.isEnabled():
            QTimer.singleShot(500, finish)
            return
        else:
            result.update(status="failed", log=dialog.log.toPlainText())
        (args.output / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        canvas.stopRendering()
        canvas.setLayers([])
        QgsProject.instance().clear()
        dialog.close()
        window.close()
        app.quit()

    dialog._run()
    QTimer.singleShot(500, finish)
    app.exec_()
    # Destroy GUI wrappers before shutting down QGIS providers. Otherwise the
    # standalone test host can crash during interpreter teardown on Windows.
    from qgis.PyQt import sip
    sip.delete(bridge)
    sip.delete(dialog)
    sip.delete(window)
    app.exitQgis()
    print(result.get("status"), flush=True)
    return 0 if result.get("status") == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
