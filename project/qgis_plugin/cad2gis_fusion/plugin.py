"""Minimal QGIS adapter. All business logic remains in the standalone package."""

from __future__ import annotations

from pathlib import Path


class CAD2GISFusionPlugin:
    def __init__(self, iface) -> None:
        self.iface = iface
        self.action = None

    def initGui(self) -> None:  # noqa: N802 - QGIS prescribed API
        from qgis.PyQt.QtGui import QIcon
        from qgis.PyQt.QtWidgets import QAction

        self.action = QAction(QIcon(), "CAD2GIS Fusion FTTH 转换", self.iface.mainWindow())
        self.action.triggered.connect(self.run)
        self.iface.addPluginToMenu("CAD2GIS Fusion", self.action)
        self.iface.addToolBarIcon(self.action)

    def unload(self) -> None:
        if self.action:
            self.iface.removePluginMenu("CAD2GIS Fusion", self.action)
            self.iface.removeToolBarIcon(self.action)

    def run(self) -> None:
        from qgis.PyQt.QtWidgets import QFileDialog, QMessageBox

        source, _ = QFileDialog.getOpenFileName(self.iface.mainWindow(), "选择 DXF 图纸", "", "DXF (*.dxf)")
        if not source:
            return
        try:
            from cad2gis.pipeline import CAD2GISPipeline
            from cad2gis.settings import AppSettings

            project_dir = Path(__file__).resolve().parents[2]
            result = CAD2GISPipeline(AppSettings.load(project_dir / "config" / "default_config.yaml")).run(Path(source))
            QMessageBox.information(self.iface.mainWindow(), "CAD2GIS 完成", f"GeoPackage：{result.output_gpkg}\n报告：{result.report_html}")
        except Exception as error:  # GUI boundary: surface error instead of crashing QGIS
            QMessageBox.critical(self.iface.mainWindow(), "CAD2GIS 失败", str(error))
