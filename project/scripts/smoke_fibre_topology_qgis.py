"""QGIS 3.44 desktop smoke for the installed fibre-topology release.

Run through ``qgis-ltr-bin.exe --code`` with an isolated profile containing
the released ``FiberWeave-QGIS.zip`` contents.  Inputs are supplied through
environment variables so the competition reference files remain outside Git.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import traceback

from qgis.PyQt.QtCore import QTimer
from qgis.PyQt.QtWidgets import QApplication
from qgis.core import Qgis, QgsProject, QgsVectorLayer
import qgis.utils


OUTPUT = Path(os.environ["FIBRE_QGIS_SMOKE_OUTPUT"]).resolve()
PACKAGE = Path(os.environ["FIBRE_QGIS_SMOKE_PACKAGE"]).resolve()
CABLE_SOURCE = Path(os.environ["FIBRE_QGIS_SMOKE_CABLE_LAYER"]).resolve()
OUTPUT.mkdir(parents=True, exist_ok=True)


def _write_result(payload: dict) -> None:
    (OUTPUT / "smoke_result.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def _layer_fingerprint(layer) -> str:
    digest = hashlib.sha256()
    for feature in sorted(layer.getFeatures(), key=lambda item: item.id()):
        digest.update(str(feature.id()).encode("ascii"))
        digest.update(bytes(feature.geometry().asWkb()))
    return digest.hexdigest()


def _finish(payload: dict) -> None:
    _write_result(payload)
    qgis.utils.iface.mapCanvas().stopRendering()
    qgis.utils.iface.mapCanvas().setLayers([])
    QgsProject.instance().clear()
    QgsProject.instance().setDirty(False)
    QTimer.singleShot(500, QApplication.instance().quit)


def _fail() -> None:
    try:
        if "tracenet_cad2gis" in qgis.utils.plugins:
            qgis.utils.unloadPlugin("tracenet_cad2gis")
    finally:
        _finish({"status": "failed", "traceback": traceback.format_exc()})


def _start() -> None:
    preview_id = None
    source = None
    before_hash = None
    before_count = None
    try:
        plugin_id = "tracenet_cad2gis"
        if not qgis.utils.loadPlugin(plugin_id):
            raise RuntimeError("QGIS could not load the released plugin")
        if not qgis.utils.startPlugin(plugin_id):
            raise RuntimeError("QGIS could not start the released plugin")
        plugin = qgis.utils.plugins[plugin_id]
        assert plugin.topology_action is not None
        assert "光纤拓扑" in plugin.topology_action.text()

        source = QgsVectorLayer(str(CABLE_SOURCE), "CABLE", "ogr")
        assert source.isValid(), CABLE_SOURCE
        QgsProject.instance().addMapLayer(source)
        qgis.utils.iface.mapCanvas().setLayers([source])
        before_hash = _layer_fingerprint(source)
        before_count = source.featureCount()
        assert not source.isEditable()

        plugin.show_topology()
        dock = plugin.topology_plugin.fibre_dock
        assert dock is not None and dock.isVisible()
        overview = dock.session.load(PACKAGE)
        dock.pm_combo.blockSignals(True)
        dock.pm_combo.clear()
        dock.pm_combo.addItem("全部 PM", None)
        for item in overview["pm_nodes"]:
            dock.pm_combo.addItem(item["code"], item["code"])
        dock.pm_combo.blockSignals(False)
        dock._render_overview(overview)
        dock._bind_map_selection()

        pm2 = dock.pm_combo.findData("JAD-MAR-0002")
        assert pm2 >= 0
        dock.pm_combo.setCurrentIndex(pm2)
        dock._select_pm()
        assert dock.tree.topLevelItemCount() > 0
        pm1 = dock.pm_combo.findData("JAD-MAR-0001")
        dock.pm_combo.setCurrentIndex(pm1)
        dock._select_pm()

        dock._show_object("CDI-JAD-MAR-01-1006")
        feature_1006 = int(dock.session.feature_id_for_object("CDI-JAD-MAR-01-1006"))
        assert source.selectedFeatureIds() == [feature_1006]
        assert dock.segment_combo.count() >= 1 and dock.segment_combo.isEnabled()

        feature_0013 = int(dock.session.feature_id_for_object("CDI-JAD-MAR-01-0013"))
        source.selectByIds([feature_0013])
        QApplication.processEvents()
        assert dock._selected_object_code == "CDI-JAD-MAR-01-0013"
        evidence_text = dock.evidence.toPlainText()
        assert "evidence_id" in evidence_text and "source_file" in evidence_text

        dock._show_object("CDI-JAD-MAR-01-1006")
        fibre_row = next(
            row
            for row in range(dock.fibre_table.rowCount())
            if dock.fibre_table.item(row, 0).text().endswith("T01:F01")
        )
        dock._activate_fibre(fibre_row, 0)
        route_codes = [
            dock.route.topLevelItem(index).text(2)
            for index in range(dock.route.topLevelItemCount())
        ]
        assert route_codes[-1] == "PBO-JAD-MAR-0009", route_codes

        dock.segment_combo.setCurrentIndex(0)
        dock._preview_corridor()
        preview_id = dock._preview_layers.layer_id
        preview = QgsProject.instance().mapLayer(preview_id)
        assert preview is not None and preview.isValid() and preview.readOnly()
        assert preview.featureCount() >= 5
        assert not source.isEditable()
        assert source.featureCount() == before_count
        assert _layer_fingerprint(source) == before_hash

        dock.resize(1500, 980)
        dock.grab().save(str(OUTPUT / "fibre_topology_dock.png"), "PNG")
        dock.close()
        QApplication.processEvents()
        assert QgsProject.instance().mapLayer(preview_id) is None
        assert dock._bound_cable_layer is None

        assert qgis.utils.unloadPlugin(plugin_id)
        QApplication.processEvents()
        assert plugin.topology_action is None
        assert plugin.topology_plugin is None
        assert QgsProject.instance().mapLayer(preview_id) is None
        assert source.featureCount() == before_count
        assert _layer_fingerprint(source) == before_hash
        _finish(
            {
                "status": "passed",
                "qgis": Qgis.QGIS_VERSION,
                "plugin_version": qgis.utils.pluginMetadata(plugin_id, "version"),
                "package": str(PACKAGE),
                "checks": [
                    "released ZIP installed in isolated profile",
                    "main-menu topology action",
                    "two-PM switching",
                    "map-to-dock and dock-to-map selection",
                    "fibre route to PBO-JAD-MAR-0009",
                    "segment preview with five or more cables",
                    "source CABLE geometry/count/edit state unchanged",
                    "dock close and plugin unload cleanup",
                ],
                "source_feature_count": before_count,
                "source_geometry_sha256": before_hash,
                "screenshot": str(OUTPUT / "fibre_topology_dock.png"),
            }
        )
    except Exception:
        _fail()


QTimer.singleShot(1500, _start)
