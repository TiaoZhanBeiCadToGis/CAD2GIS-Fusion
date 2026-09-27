"""Read-only QGIS dock for browsing a versioned fibre topology package."""

import json

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QComboBox,
    QDockWidget,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QSplitter,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .fibre_adapter import FibreTopologySession


class FibreTopologyDock(QDockWidget):
    PREVIEW_LAYER_PREFIX = "CAD2GIS_TOPOLOGY_PREVIEW_"

    def __init__(self, iface):
        super().__init__("CAD2GIS 光纤拓扑（只读）", iface.mainWindow())
        self.iface = iface
        self.session = FibreTopologySession()
        self._preview_layer_id = None
        self._selected_object_code = None
        root = QWidget(self)
        layout = QVBoxLayout(root)

        controls = QHBoxLayout()
        self.open_button = QPushButton("加载拓扑包")
        self.pm_combo = QComboBox()
        self.pm_combo.addItem("全部 PM", None)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("搜索光缆或设备编号")
        self.expand_button = QPushButton("临时展开重合光缆")
        controls.addWidget(self.open_button)
        controls.addWidget(QLabel("PM"))
        controls.addWidget(self.pm_combo)
        controls.addWidget(self.search_edit, 1)
        controls.addWidget(self.expand_button)
        layout.addLayout(controls)

        splitter = QSplitter(Qt.Horizontal)
        self.results = QListWidget()
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["拓扑对象", "类型"])
        splitter.addWidget(self.results)
        splitter.addWidget(self.tree)
        layout.addWidget(splitter, 1)

        self.tabs = QTabWidget()
        self.fibre_table = QTableWidget(0, 5)
        self.fibre_table.setHorizontalHeaderLabels(
            ["纤芯", "全局号", "业务状态", "连接状态", "可信度"]
        )
        self.detail = QTextEdit()
        self.detail.setReadOnly(True)
        self.evidence = QTextEdit()
        self.evidence.setReadOnly(True)
        self.issues = QTextEdit()
        self.issues.setReadOnly(True)
        self.tabs.addTab(self.fibre_table, "束管/纤芯")
        self.tabs.addTab(self.detail, "详情")
        self.tabs.addTab(self.evidence, "证据")
        self.tabs.addTab(self.issues, "问题")
        layout.addWidget(self.tabs, 1)
        self.setWidget(root)

        self.open_button.clicked.connect(self._open_package)
        self.pm_combo.currentIndexChanged.connect(self._select_pm)
        self.search_edit.textChanged.connect(self._search)
        self.results.itemActivated.connect(self._activate_result)
        self.tree.itemActivated.connect(self._activate_tree)
        self.expand_button.clicked.connect(self._preview_corridor)

    def _open_package(self):
        directory = QFileDialog.getExistingDirectory(self, "选择 fibre topology 包")
        if not directory:
            return
        overview = self.session.load(directory)
        self.pm_combo.blockSignals(True)
        self.pm_combo.clear()
        self.pm_combo.addItem("全部 PM", None)
        for item in overview["pm_nodes"]:
            self.pm_combo.addItem(item["code"], item["code"])
        self.pm_combo.blockSignals(False)
        self._render_overview(overview)

    def _select_pm(self):
        if self.session.loaded:
            self._render_overview(self.session.select_pm(self.pm_combo.currentData()))

    def _search(self, text):
        self.results.clear()
        if not self.session.loaded or not text.strip():
            return
        for item in self.session.search(text):
            self.results.addItem(f"{item['object_code']}  [{item['object_kind']}]")
            self.results.item(self.results.count() - 1).setData(Qt.UserRole, item["object_code"])

    def _render_overview(self, overview):
        self.tree.clear()
        nodes = {}
        for edge in overview["edges"]:
            origin = nodes.setdefault(
                edge["origin"], QTreeWidgetItem(self.tree, [edge["origin"] or "未知", "节点"])
            )
            child = QTreeWidgetItem(origin, [edge["cable_code"], "光缆"])
            child.setData(0, Qt.UserRole, edge["cable_code"])
            QTreeWidgetItem(child, [edge["extremity"] or "未知", "节点"])

    def _activate_result(self, item):
        self._show_object(item.data(Qt.UserRole))

    def _activate_tree(self, item):
        code = item.data(0, Qt.UserRole)
        if code:
            self._show_object(code)

    def _show_object(self, code):
        self._selected_object_code = code
        payload = self.session.select_object(code)
        self.detail.setPlainText(json.dumps(payload.get("attributes", {}), ensure_ascii=False, indent=2))
        self.evidence.setPlainText(json.dumps(payload.get("evidence", []), ensure_ascii=False, indent=2))
        self.issues.setPlainText(json.dumps(payload.get("issues", []), ensure_ascii=False, indent=2))
        self.fibre_table.setRowCount(0)
        for tube in payload.get("fibre_matrix", {}).get("tubes", []):
            for fibre in tube["fibres"]:
                row = self.fibre_table.rowCount()
                self.fibre_table.insertRow(row)
                values = (
                    fibre["fibre_id"],
                    fibre["global_no"],
                    fibre["service_state"],
                    fibre["connection_state"],
                    fibre["certainty"],
                )
                for column, value in enumerate(values):
                    self.fibre_table.setItem(row, column, QTableWidgetItem(str(value)))

    def _preview_corridor(self):
        code = self._selected_object_code
        if not code:
            return
        preview = self.session.corridor_preview(code)
        self.detail.setPlainText(json.dumps(preview, ensure_ascii=False, indent=2))
        self._replace_preview_layer(preview)

    def _replace_preview_layer(self, preview):
        from qgis.core import (
            QgsCategorizedSymbolRenderer,
            QgsFeature,
            QgsField,
            QgsLineSymbol,
            QgsProject,
            QgsRendererCategory,
            QgsVectorLayer,
            QgsWkbTypes,
        )
        from qgis.PyQt.QtCore import QVariant

        project = QgsProject.instance()
        if self._preview_layer_id:
            project.removeMapLayer(self._preview_layer_id)
            self._preview_layer_id = None
        source_layers = project.mapLayersByName("CABLE")
        if not source_layers or not preview.get("members"):
            return
        source = source_layers[0]
        geometry_name = QgsWkbTypes.displayString(source.wkbType())
        auth_id = source.crs().authid()
        uri = geometry_name + (f"?crs={auth_id}" if auth_id else "")
        layer = QgsVectorLayer(
            uri,
            f"{self.PREVIEW_LAYER_PREFIX}{preview.get('corridor_id') or 'single'}",
            "memory",
        )
        provider = layer.dataProvider()
        provider.addAttributes(
            [QgsField("cable_code", QVariant.String), QgsField("offset_idx", QVariant.Int)]
        )
        layer.updateFields()
        features = []
        categories = []
        palette = ("#2563eb", "#dc2626", "#16a34a", "#9333ea", "#ea580c")
        for index, member in enumerate(preview["members"]):
            source_id = member.get("source_feature_id")
            if source_id is None:
                continue
            source_feature = source.getFeature(int(source_id))
            if not source_feature.isValid() or source_feature.geometry().isNull():
                continue
            feature = QgsFeature(layer.fields())
            feature.setGeometry(source_feature.geometry())
            feature.setAttributes(
                [member["cable_code"], int(member["display_offset_index"])]
            )
            features.append(feature)
            symbol = QgsLineSymbol.createSimple(
                {"color": palette[index % len(palette)], "width": "0.9"}
            )
            symbol.symbolLayer(0).setOffset(
                float(member["display_offset_index"]) * 1.2
            )
            categories.append(
                QgsRendererCategory(
                    int(member["display_offset_index"]),
                    symbol,
                    member["cable_code"],
                )
            )
        if not features:
            return
        provider.addFeatures(features)
        layer.setRenderer(QgsCategorizedSymbolRenderer("offset_idx", categories))
        layer.setReadOnly(True)
        project.addMapLayer(layer)
        self._preview_layer_id = layer.id()

    def closeEvent(self, event):
        if self._preview_layer_id:
            from qgis.core import QgsProject

            QgsProject.instance().removeMapLayer(self._preview_layer_id)
            self._preview_layer_id = None
        super().closeEvent(event)
