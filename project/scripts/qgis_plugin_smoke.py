"""QGIS Desktop startup smoke test for the installed FiberWeave plugin.

Run only through QGIS' ``--code`` option.  The script opens the real plugin,
executes its bundled offline sample, captures UI evidence and exits QGIS.
"""

from __future__ import annotations

import json
import hashlib
import os
from pathlib import Path
import sys
import time
import traceback

from qgis.PyQt.QtCore import QSettings, QTimer
from qgis.PyQt.QtWidgets import QApplication
from qgis.core import QgsProject
import qgis.utils


OUTPUT = Path(os.environ["FIBERWEAVE_QGIS_SMOKE_DIR"]).resolve()
OUTPUT.mkdir(parents=True, exist_ok=True)
DEADLINE = time.monotonic() + 600.0
SMOKE_INPUT = os.environ.get("FIBERWEAVE_QGIS_SMOKE_INPUT", "").strip()
SMOKE_PROFILE = os.environ.get("FIBERWEAVE_QGIS_SMOKE_PROFILE", "").strip()
SMOKE_BASEMAP = os.environ.get("FIBERWEAVE_QGIS_SMOKE_BASEMAP", "street").strip().lower()
dialog = None
capture_scheduled = False
CYCLES = int(os.environ.get("FIBERWEAVE_QGIS_SMOKE_CYCLES", "1"))
runs = []
run_started = 0.0
entry_checks = {}
qt_errors = []


def _exception(kind, value, tb):
    qt_errors.append("".join(traceback.format_exception(kind, value, tb)))


sys.excepthook = _exception


def _finish(payload: dict) -> None:
    global dialog
    payload["qt_errors"] = list(qt_errors)
    if qt_errors:
        payload["status"] = "failed"
    (OUTPUT / "smoke_result.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    # Generated smoke projects contain freshly written style metadata, which
    # can mark the singleton dirty and trigger an invisible save prompt during
    # automated shutdown. The artifacts are already persisted and validated.
    # Release script-owned widgets and provider layers before desktop shutdown.
    # Otherwise retained Python wrappers can outlive their Qt/C++ owners.
    qgis.utils.iface.mapCanvas().stopRendering()
    qgis.utils.iface.mapCanvas().setLayers([])
    QgsProject.instance().clear()
    if "fiberweave" in qgis.utils.plugins:
        qgis.utils.unloadPlugin("fiberweave")
    if dialog is not None:
        dialog.close()
        dialog.deleteLater()
        dialog = None
    QgsProject.instance().setDirty(False)
    QTimer.singleShot(700, QApplication.instance().quit)


def _fail(message: str) -> None:
    _finish({"status": "failed", "message": message})


def _poll() -> None:
    global capture_scheduled
    if dialog.last_result is not None:
        if not capture_scheduled:
            capture_scheduled = True
            dialog._locate_result()
            if dialog.review_button.isEnabled() and os.environ.get("FIBERWEAVE_QGIS_SMOKE_REVIEW", "1") == "1":
                dialog._open_review()
            qgis.utils.iface.mapCanvas().refresh()
            QTimer.singleShot(4500, _capture)
        return
    if time.monotonic() >= DEADLINE:
        _fail("Timed out waiting for the FiberWeave conversion task")
        return
    if dialog.task is not None:
        QTimer.singleShot(250, _poll)
        return
    if dialog.task is None:
        _fail(dialog.log.toPlainText())
        return
    QTimer.singleShot(250, _poll)


def _capture() -> None:
    global capture_scheduled, run_started
    payload = dialog.last_result
    gpkg = next(Path(payload["output_dir"]).glob("gpkg/*.gpkg"))
    runs.append({"output_dir": payload["output_dir"], "gpkg": str(gpkg),
                 "sha256": hashlib.sha256(gpkg.read_bytes()).hexdigest(),
                 "seconds": time.monotonic()-run_started,
                 "llm": payload.get("stats", {}).get("llm_context", {}),
                 "source_epsg_ui": dialog.source_epsg.text()})
    if len(runs) < CYCLES:
        capture_scheduled = False
        run_started = time.monotonic()
        run_started = time.monotonic()
        dialog._run()
        QTimer.singleShot(250, _poll)
        return
    assert len({r["output_dir"] for r in runs}) == len(runs)
    assert all(hashlib.sha256(Path(r["gpkg"]).read_bytes()).hexdigest() == r["sha256"] for r in runs)
    dialog.grab().save(str(OUTPUT / "plugin_dialog.png"), "PNG")
    qgis.utils.iface.mapCanvas().grab().save(str(OUTPUT / "map_canvas.png"), "PNG")
    project = QgsProject.instance()
    layers = sorted(layer.name() for layer in project.mapLayers().values())
    root_nodes = {
        node.layer().name(): node.isVisible()
        for node in project.layerTreeRoot().findLayers()
        if node.layer() is not None
    }
    default_extent = project.viewSettings().defaultViewExtent()
    _finish({
        "status": "passed",
        "entry_checks": entry_checks,
        "runs": runs,
        "previous_outputs_unchanged": True,
        "run_button_enabled": dialog.run_button.isEnabled(),
        "plugin_version": qgis.utils.pluginMetadata("fiberweave", "version"),
        "input": dialog.input_edit.text(),
        "output": dialog.output_edit.text(),
        "llm_enabled": dialog.llm_check.isChecked(),
        "llm_status": dialog.llm_status.text(),
        "structural_health": dialog.health_value.text(),
        "automatic_mapping": dialog.mapping_value.text(),
        "verified_accuracy": dialog.accuracy_value.text(),
        "accuracy_evidence": dialog.accuracy_note.text(),
        "layers": layers,
        "review_layers": [
            {"name": layer.name(), "count": layer.featureCount(), "read_only": layer.readOnly()}
            for layer in project.mapLayers().values()
            if layer.customProperty("FiberWeave/data_role") == "REVIEW_CANDIDATE"
        ],
        "root_layers": root_nodes,
        "project_crs": project.crs().authid(),
        "default_extent": default_extent.toString(),
        "standard_qgz": (
            dialog.last_presentation.get("qgz")
            if dialog.last_presentation else None
        ),
        "report_html": dialog.last_result.get("report_html"),
    })


def _start_conversion() -> None:
    """Wait for the real intake subprocess, as the enabled button does."""
    global run_started
    try:
        if dialog.run_button.isEnabled():
            run_started = time.monotonic()
            dialog.run_button.click()
            assert dialog.task is not None, dialog.log.toPlainText()
            QTimer.singleShot(250, _poll)
        elif time.monotonic() >= DEADLINE:
            _fail("Timed out waiting for CAD inspection: " + dialog.crs_note.text())
        elif dialog.run_button.text() == "请重新选择图纸以重试":
            _fail(dialog.crs_note.text())
        else:
            QTimer.singleShot(250, _start_conversion)
    except Exception:
        _fail(traceback.format_exc())


def _start() -> None:
    global dialog, run_started
    try:
        settings = QSettings()
        obsolete_engine = os.environ.get("FIBERWEAVE_QGIS_SMOKE_SAVED_ENGINE")
        if obsolete_engine:
            settings.setValue("FiberWeave/CAD2GIS/engine", obsolete_engine)
            settings.sync()
        entry_checks["saved_engine_before"] = settings.value("FiberWeave/CAD2GIS/engine", "")
        plugin_id = "fiberweave"
        if plugin_id not in qgis.utils.plugins:
            if not qgis.utils.loadPlugin(plugin_id):
                raise RuntimeError("QGIS could not load the installed plugin")
            if not qgis.utils.startPlugin(plugin_id):
                raise RuntimeError("QGIS could not start the installed plugin")
        assert qgis.utils.unloadPlugin(plugin_id), "Plugin unload failed"
        assert qgis.utils.loadPlugin(plugin_id) and qgis.utils.startPlugin(plugin_id), "Plugin reload failed"
        entry_checks["load_unload_reload"] = True
        plugin = qgis.utils.plugins[plugin_id]
        module = __import__(plugin_id)
        assert callable(module.classFactory)
        assert plugin.provider.id() == "fiberweave"
        entry_checks["classFactory"] = True
        entry_checks["module_file"] = module.__file__
        entry_checks["processing_provider"] = plugin.provider.id()
        # Exercise the menu first in a normal installed host. Adding
        # engine/qgis_plugin to sys.path would hide broken package imports.
        assert "cad2gis_design" not in sys.modules
        assert plugin.workbench is None
        plugin.conversion_action.trigger()
        dialog = plugin.dialog
        assert dialog is not None and dialog.isVisible()
        entry_checks["direct_conversion_menu"] = True
        theme = sys.modules["qgis_plugin.cad2gis_design.workbench.theme"]
        engine = Path(__import__(plugin_id).__file__).parent / "engine"
        assert Path(theme.__file__).resolve().is_relative_to(engine.resolve())
        assert Path(dialog.engine_edit.text()).resolve() == engine.resolve()
        assert Path(settings.value("FiberWeave/CAD2GIS/engine", "")).resolve() == engine.resolve()
        entry_checks["restored_engine"] = dialog.engine_edit.text()
        entry_checks["theme_path"] = theme.__file__
        assert "cad2gis_design" not in sys.modules
        dialog.close()
        plugin.show_workbench()
        plugin.workbench.actions["convert"].trigger()
        assert plugin.dialog is dialog and dialog.isVisible() and not dialog._closing
        entry_checks["workbench_conversion_action"] = True
        dialog.resize(1050, 960)
        if SMOKE_INPUT:
            dialog.input_edit.setText(SMOKE_INPUT)
            dialog.profile_edit.setText(SMOKE_PROFILE)
            dialog.source_epsg.clear()
            dialog.target_epsg.clear()
            dialog._inspect_input()
            dialog.llm_check.setChecked(os.environ.get("FIBERWEAVE_QGIS_SMOKE_LLM") == "1")
        else:
            dialog._load_demo()
        dialog.output_edit.setText(str(OUTPUT / "delivery"))
        dialog.basemap_combo.setCurrentIndex(dialog.basemap_combo.findData("off"))
        QTimer.singleShot(250, _start_conversion)
    except Exception:
        _fail(traceback.format_exc())


QTimer.singleShot(1800, _start)
