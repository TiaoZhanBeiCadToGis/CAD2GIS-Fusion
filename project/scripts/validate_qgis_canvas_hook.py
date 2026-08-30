# -*- coding: utf-8 -*-
"""Validate label-first rendering for a QGZ containing remote XYZ layers.

Run with QGIS Python, for example:
  python-qgis-ltr.bat validate_qgis_canvas_hook.py path/to/project.qgz

The check uses the macro embedded in the project, not an imported local copy.
It also verifies that the hook leaves the project layer tree unchanged.
"""

from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from qgis.core import QgsApplication, QgsProject
from qgis.gui import QgsMapCanvas


class _Iface:
    def __init__(self, canvas: QgsMapCanvas):
        self._canvas = canvas

    def mapCanvas(self) -> QgsMapCanvas:
        return self._canvas


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("project", type=Path)
    parser.add_argument("--timeout", type=float, default=30.0)
    args = parser.parse_args()

    app = QgsApplication([], True)
    app.initQgis()
    project = QgsProject.instance()
    project_path = args.project.resolve()
    if not project.read(str(project_path)):
        raise SystemExit(f"Cannot read QGIS project: {project_path}")
    macro, ok = project.readEntry("Macros", "/pythonCode", "")
    if not ok or not macro.strip():
        raise SystemExit("QGZ has no embedded interactive canvas macro")

    canvas = QgsMapCanvas()
    canvas.resize(1400, 1000)
    canvas.setDestinationCrs(project.crs())
    visible_layers = [
        node.layer()
        for node in project.layerTreeRoot().findLayers()
        if node.layer() is not None and node.isVisible()
    ]
    canvas.setLayers(visible_layers)
    canvas.setExtent(project.viewSettings().defaultViewExtent())
    layer_tree_before = [node.name() for node in project.layerTreeRoot().children()]

    namespace = {"__name__": "cad2gis_embedded_qgis_macro"}
    exec(compile(macro, f"{project_path}!pythonCode", "exec"), namespace)
    namespace["iface"] = _Iface(canvas)

    started = time.perf_counter()
    overlay_seconds = None
    main_complete_seconds = None

    def _complete(*_args):
        nonlocal main_complete_seconds
        main_complete_seconds = time.perf_counter() - started

    canvas.renderComplete.connect(_complete)
    namespace["openProject"]()
    deadline = started + args.timeout
    while time.perf_counter() < deadline:
        app.processEvents()
        overlay = namespace.get("_overlay")
        if overlay is not None and overlay.isVisible() and overlay_seconds is None:
            overlay_seconds = time.perf_counter() - started
        if main_complete_seconds is not None and not canvas.isDrawing():
            # A warm XYZ cache may finish before the preview can be observed.
            if overlay_seconds is not None or main_complete_seconds <= 1.0:
                break
        time.sleep(0.01)

    overlay = namespace.get("_overlay")
    layer_tree_after = [node.name() for node in project.layerTreeRoot().children()]
    result = {
        "project": str(project_path),
        "overlay_seconds": round(overlay_seconds, 3) if overlay_seconds is not None else None,
        "main_complete_seconds": (
            round(main_complete_seconds, 3) if main_complete_seconds is not None else None
        ),
        "overlay_visible_after_main": overlay.isVisible() if overlay is not None else None,
        "layer_tree_unchanged": layer_tree_before == layer_tree_after,
        "layer_tree": layer_tree_after,
    }
    print(json.dumps(result, ensure_ascii=False))

    success = (
        main_complete_seconds is not None
        and layer_tree_before == layer_tree_after
        and (overlay_seconds is not None or main_complete_seconds <= 1.0)
        and (overlay is None or not overlay.isVisible())
    )
    namespace["closeProject"]()
    canvas.close()
    app.exitQgis()
    return 0 if success else 2


if __name__ == "__main__":
    raise SystemExit(main())
