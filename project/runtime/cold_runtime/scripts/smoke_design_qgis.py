"""Actual PyQGIS/Qt SYNTHETIC_TEST smoke; no installed profile changes.

Run with python-qgis-ltr.bat and QT_QPA_PLATFORM=offscreen. Outputs go to a new
temporary directory, or an explicitly supplied new directory outside final.
"""
from pathlib import Path
import argparse
import json
import os
import sys
import tempfile


def make_package(path, *, relative=False, zm=False):
    from shapely import from_wkt
    from cad2gis.design.models import (
        CandidateObject, CandidateRelation, ConstraintResult, Scenario, ScoreBreakdown,
    )
    from cad2gis.design.writers import write_candidate_package

    def common(cid):
        return dict(scenario_id="synthetic", candidate_id=cid, candidate_kind="DESIGN_CANDIDATE",
                    source_objects=["source-" + cid], generation_rule="SYNTHETIC_TEST",
                    design_reason="合成技术预演，不是真实工程建议", input_version="synthetic-input-v1",
                    rule_version="synthetic-rule-v1", confidence=0.8,
                    constraint_results=[ConstraintResult("SYNTHETIC_EVIDENCE", "PASS", True,
                        candidate_ids=[cid], details={"evidence_ref": "synthetic-only"})])
    original = from_wkt("POINT ZM (1 2 3 4)" if zm else "POINT (1 2)")
    proposed = from_wkt("POINT ZM (3 4 5 6)" if zm else "POINT (3 4)")
    scenario = Scenario(
        scenario_id="synthetic", mode="COMPLETION",
        spatial_status="RELATIVE_SPACE" if relative else "GEOREFERENCED",
        input_version="synthetic-input-v1", rule_version="synthetic-rule-v1",
        input_manifest_ref="SYNTHETIC_TEST/manifest", profile="SYNTHETIC_TEST",
        candidate_objects=[CandidateObject(**common(cid), feature_type="BOITE",
            original_geometry=original, proposed_geometry=proposed, attributes={"CAPACITE": None})
            for cid in ("box", "other", "choices")],
        candidate_relations=[CandidateRelation(**common("link"), relation_type="SYNTHETIC_LINK",
            source_object_id="box", target_object_id="other")],
        metadata={"sample_kind": "SYNTHETIC_TEST"})
    write_candidate_package([scenario], path, sample_kind="SYNTHETIC_TEST",
        output_crs=None if relative else "EPSG:4326",
        evidence={"synthetic": {"box": [{"reference": "synthetic-only", "note": "不是人工签字证据"}]}},
        scores={"synthetic": ScoreBreakdown(components={"coverage": None}, eligible=False)},
        alternatives={"synthetic": {"choices": ["box", "other"]}})


def run(output, fixtures, engineering_workspace=None):
    from qgis.core import (
        Qgis, QgsApplication, QgsCoordinateReferenceSystem, QgsFeature,
        QgsGeometry, QgsProject, QgsVectorLayer, QgsWkbTypes,
    )
    from qgis.gui import QgsMapCanvas
    from qgis.PyQt.QtCore import QEventLoop, QTimer, Qt
    from qgis.PyQt.QtGui import QColor, QFont, QFontDatabase
    from qgis.PyQt.QtWidgets import QMainWindow
    from qgis_plugin.cad2gis_design.dock import DesignReviewDock
    from qgis_plugin.cad2gis_design.engineering_dock import EngineeringWorkspaceDock

    app = QgsApplication([], False)
    app.initQgis()
    # The offscreen database can be empty. Load installed fonts only in smoke.
    for path in (str(Path(os.environ.get("WINDIR", "")) / "Fonts/arial.ttf"), str(Path(os.environ.get("WINDIR", "")) / "Fonts/msyh.ttc")):
        assert QFontDatabase.addApplicationFont(path) >= 0, path
    app.setFont(QFont("Microsoft YaHei", 10))
    project = QgsProject.instance()
    window = QMainWindow()
    canvas = QgsMapCanvas(window)
    window.setCentralWidget(canvas)
    canvas.setDestinationCrs(QgsCoordinateReferenceSystem("EPSG:4326"))
    fact = QgsVectorLayer("Point?crs=EPSG:4326", "existing synthetic fact — read only", "memory")
    feature = QgsFeature()
    feature.setGeometry(QgsGeometry.fromWkt("POINT (2 3)"))
    assert fact.dataProvider().addFeatures([feature])[0]
    fact.renderer().symbol().setColor(QColor("#336633"))
    project.addMapLayer(fact)
    fact_style = fact.styleManager().style("").xmlData()
    fact_symbol = fact.renderer().symbol().symbolLayer(0).properties()
    fact_wkb = bytes(next(fact.getFeatures()).geometry().asWkb())
    visible = project.layerTreeRoot().findLayer(fact.id()).itemVisibilityChecked()
    canvas.setLayers([fact])

    class Iface:
        def __init__(self):
            self.menus = []
            self.docks = []

        def mainWindow(self):
            return window

        def mapCanvas(self):
            return canvas

        def addPluginToMenu(self, name, action):
            self.menus.append(action)

        def removePluginMenu(self, name, action):
            self.menus.remove(action)

        def addDockWidget(self, area, widget):
            self.docks.append(widget)
            window.addDockWidget(area, widget)

        def removeDockWidget(self, widget):
            self.docks.remove(widget)
            window.removeDockWidget(widget)

    confirmations = []
    allow = [True]

    def confirm(kind, message):
        confirmations.append((kind, message))
        return allow[0]

    dock = DesignReviewDock(Iface(), confirm_callback=confirm)
    window.addDockWidget(Qt.RightDockWidgetArea, dock)
    window.resize(1450, 1050)
    window.show()
    try:
        if engineering_workspace is not None:
            engineering = EngineeringWorkspaceDock(
                Iface(), confirm_callback=confirm
            )
            window.addDockWidget(Qt.RightDockWidgetArea, engineering)
            assert engineering.load_workspace(engineering_workspace)
            if len(engineering.session.options()) > 1:
                engineering.option_combo.setCurrentIndex(1)
            engineering.candidate_list.setCurrentRow(0)
            engineering.session.preview_action(
                "REJECT",
                actor="synthetic-smoke-actor",
                reason="Synthetic workbench smoke preview only.",
            )
            allow[0] = False
            assert not engineering.request_close()
            allow[0] = True
            assert engineering.request_close()
        gpkg = QgsVectorLayer(str(fixtures / "zm" / "proposed_design.gpkg") + "|layername=candidate_objects", "ZM check", "ogr")
        assert gpkg.isValid()
        g = next(gpkg.getFeatures()).geometry()
        assert QgsWkbTypes.hasZ(g.wkbType()) and QgsWkbTypes.hasM(g.wkbType())
        point = g.constGet()
        assert (point.x(), point.y(), point.z(), point.m()) == (3, 4, 5, 6)
        del gpkg, g, point

        assert dock.load_package(fixtures / "geo")
        assert dock.actor.text() == dock.reason.text() == ""
        assert "SYNTHETIC_TEST" in dock.banner.text() and "NOT_PUBLISHED" in dock.banner.text()
        assert len(dock.preview_layer_ids) == 2, (dock.status.text(), QgsGeometry.fromWkb.__doc__)
        assert all(project.mapLayer(lid).crs().authid() == "EPSG:4326" for lid in dock.preview_layer_ids)
        assert not fact.isEditable()
        dock.actor.setText("synthetic-smoke-actor")
        dock.reason.setText("仅合成烟雾验证；不代签真实身份")
        dock.missing.setPlainText("缺少权威端口证据")
        dock.role.setText("测试责任角色")
        cancelled_before = dock.session.snapshot()
        allow[0] = False
        assert not dock.perform_action("ACCEPT")
        assert dock.session.snapshot() == cancelled_before
        allow[0] = True
        dock.changes.setPlainText('{"design_status":"APPROVED"}')
        assert not dock.perform_action("MODIFY")
        assert dock.session.snapshot() == cancelled_before
        for action, status in (("ACCEPT", "APPROVED"), ("REJECT", "REJECTED"),
                               ("NEEDS_INFORMATION", "NEEDS_INFORMATION"), ("MODIFY", "REVIEWED")):
            dock.changes.setPlainText('{"attributes":{"note":"synthetic modification"}}')
            before = dock.session.snapshot()["scenarios"]
            assert dock.preview_action(action) is not None
            assert dock.session.snapshot()["scenarios"] == before
            dock.action_buttons[action].click()
            assert dock.session.payload()["candidate"]["design_status"] == status
            if action == "MODIFY":
                assert not dock.perform_action("ACCEPT")
                assert "revalidation" in dock.status.text()
            dock.action_buttons["UNDO"].click()
            assert dock.session.snapshot()["scenarios"] == before

        before = dock.session.snapshot()
        ids = set(dock.preview_layer_ids)
        assert not dock.load_package(output / "missing")
        assert dock.session.snapshot() == before and set(dock.preview_layer_ids) == ids
        allow[0] = False
        assert not dock.load_package(fixtures / "zm")
        assert not dock.close()
        assert dock.session.snapshot() == before and set(dock.preview_layer_ids) == ids
        allow[0] = True
        audit = output / "audit.json"
        assert dock.save_audit(audit)
        saved = audit.read_bytes()
        assert json.loads(saved)["history"]["synthetic"]
        assert not dock.save_audit(audit) and audit.read_bytes() == saved
        assert dock.load_package(fixtures / "zm")
        assert len(dock.preview_layer_ids) == 2
        for lid in dock.preview_layer_ids:
            geometry = next(project.mapLayer(lid).getFeatures()).geometry()
            assert QgsWkbTypes.hasZ(geometry.wkbType()) and QgsWkbTypes.hasM(geometry.wkbType())
        assert dock.load_package(fixtures / "relative")
        assert not dock.preview_layer_ids
        assert "RELATIVE_SPACE" in dock.details.toPlainText()
        assert set(project.mapLayers()) == {fact.id()}
        assert dock.load_package(fixtures / "geo")
        dock.candidates.setCurrentRow(2)
        assert dock.alternatives.count() == 2
        dock.alternatives.setCurrentRow(1)
        dock.choose_alternative()
        assert dock.session.candidate_id == "other"
        dock.previous.click()
        assert dock.session.candidate_id == "box"
        assert dock.preview_action("MODIFY") is not None
        app.processEvents()
        canvas.setLayers([project.mapLayer(lid) for lid in dock.preview_layer_ids] + [fact])
        canvas.zoomToFullExtent()
        loop = QEventLoop()
        canvas.mapCanvasRefreshed.connect(loop.quit)
        QTimer.singleShot(5000, loop.quit)
        canvas.refresh()
        loop.exec_()
        canvas.mapCanvasRefreshed.disconnect(loop.quit)
        assert not canvas.isDrawing(), "Map render did not complete within 5 seconds"
        app.processEvents()
        assert window.grab().save(str(output / "qgis-review-preview.png"))
        dock.action_buttons["MODIFY"].click()
        assert dock.session.dirty
        assert dock.close()
        app.processEvents()
        assert not dock.preview_layer_ids and set(project.mapLayers()) == {fact.id()}
        # Exercise the real host protocol, not merely QDockWidget.close().
        import qgis.utils as plugin_manager
        from qgis_plugin.cad2gis_design.plugin import DesignReviewPlugin
        plugin_iface = Iface()
        package_name = "cad2gis_design_SYNTHETIC_TEST_lifecycle"
        assert package_name not in plugin_manager.plugins
        errors = []
        original_show_exception = plugin_manager.showException
        plugin_manager.showException = lambda *args, **kwargs: errors.append(args)
        plugin = None
        try:
            for saved_session in (False, True):
                plugin = DesignReviewPlugin(plugin_iface)
                plugin.initGui()
                plugin.run()
                plugin.dock._confirm_callback = confirm
                assert plugin.dock.load_package(fixtures / "geo")
                plugin.dock.session.apply(plugin.dock.session.prepare(
                    "ACCEPT", actor="synthetic-host-test", reason="仅宿主生命周期测试"))
                owned = set(plugin.dock.preview_layer_ids)
                assert len(owned) == 2
                plugin_manager.plugins[package_name] = plugin
                plugin_manager.active_plugins.append(package_name)
                allow[0] = False
                if saved_session:
                    plugin.dock.session.save_audit(output / "host-saved-audit.json")
                else:
                    assert plugin_manager.unloadPlugin(package_name) is False
                    assert plugin_manager.plugins[package_name] is plugin
                    assert plugin_manager.active_plugins.count(package_name) == 1
                    assert plugin.dock.session.dirty and owned <= set(project.mapLayers())
                    plugin.run()  # Same managed instance: no second Dock or menu.
                    assert len(plugin_iface.docks) == 1
                    assert len(plugin_iface.menus) == 3
                    assert len(errors) == 1 and "未保存" in str(errors[0][1])
                    allow[0] = True
                assert plugin_manager.unloadPlugin(package_name) is True
                assert package_name not in plugin_manager.plugins
                assert package_name not in plugin_manager.active_plugins
                assert plugin.dock is None and plugin.action is None
                assert not plugin_iface.docks and not plugin_iface.menus
                assert not (owned & set(project.mapLayers()))
                plugin = None
        finally:
            allow[0] = True
            if plugin is not None:
                plugin.unload()
            plugin_manager.plugins.pop(package_name, None)
            if package_name in plugin_manager.active_plugins:
                plugin_manager.active_plugins.remove(package_name)
            plugin_manager.showException = original_show_exception
        assert not fact.isEditable() and bytes(next(fact.getFeatures()).geometry().asWkb()) == fact_wkb
        assert fact.renderer().symbol().symbolLayer(0).properties() == fact_symbol
        assert fact.styleManager().style("").xmlData() == fact_style
        assert project.layerTreeRoot().findLayer(fact.id()).itemVisibilityChecked() == visible
        assert any(kind == "discard" for kind, _ in confirmations)
        assert sum(kind == "action" for kind, _ in confirmations) == 10
        print(json.dumps({"status": "PASS", "qgis": Qgis.QGIS_VERSION,
                          "sample_kind": "SYNTHETIC_TEST", "publication_status": "NOT_PUBLISHED",
                          "screenshot": str(output / "qgis-review-preview.png"),
                          "checks": "Dock/load/preview/5-actions/full-undo/invalid-reload/cancel-close/audit/exclusive/XYZM/relative/host-unload-cancel-discard-saved/no-fact-edit/cleanup"}))
    finally:
        allow[0] = True
        dock.close()
        canvas.setLayers([])
        window.close()
        project.removeMapLayer(fact.id())  # smoke-owned synthetic fixture only
        app.processEvents()
        # Let Qt destroy its widgets before QGIS provider shutdown at process exit.


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path)
    parser.add_argument("--prepare-only", action="store_true", help="Generate synthetic packages without starting the QGIS UI")
    parser.add_argument("--fixtures", type=Path, help="Packages previously generated by --prepare-only")
    parser.add_argument(
        "--engineering-workspace",
        type=Path,
        help="Optional synthetic engineering workspace for the new five-tab workbench smoke",
    )
    args = parser.parse_args()
    project_root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(project_root))
    if args.output:
        output = args.output.resolve()
        if "final" in {part.lower() for part in output.parts}:
            parser.error("SYNTHETIC_TEST must never be written under final")
        output.mkdir(parents=True, exist_ok=False)
    else:
        output = Path(tempfile.mkdtemp(prefix="cad2gis-qgis-SYNTHETIC_TEST-"))
    if args.prepare_only:
        for name, kwargs in (("geo", {}), ("zm", {"zm": True}), ("relative", {"relative": True})):
            make_package(output / name, **kwargs)
        print(str(output))
        return
    if args.fixtures is None:
        parser.error("先用匹配依赖的 Python --prepare-only 生成合成候选包，再传 --fixtures")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    run(
        output,
        args.fixtures.resolve(),
        None
        if args.engineering_workspace is None
        else args.engineering_workspace.resolve(),
    )


if __name__ == "__main__":
    main()
