"""Five-tab desktop workbench backed only by the shared engineering adapter."""

from __future__ import annotations

import json

from qgis.core import QgsProject, QgsVectorLayer
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QComboBox,
    QDockWidget,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPlainTextEdit,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .engineering_adapter import EngineeringWorkspaceSession
from .workbench.theme import apply_theme, set_role


def _text(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)


def _candidate_hard_blocked(payload: dict[str, object] | None) -> bool:
    if not payload:
        return True
    candidate = payload.get("candidate", {})
    constraints = (
        candidate.get("constraint_results", [])
        if isinstance(candidate, dict)
        else []
    )
    return any(
        isinstance(item, dict)
        and item.get("hard_constraint") is True
        and item.get("status") in {"FAIL", "UNVERIFIABLE", "ERROR"}
        for item in constraints
    )


class EngineeringWorkspaceDock(QDockWidget):
    TAB_NAMES = (
        "项目概览",
        "方案比较",
        "地图与对象",
        "证据与审查",
        "版本与导出",
    )

    def __init__(
        self,
        iface,
        *,
        confirm_callback=None,
        review_input_callback=None,
    ):
        super().__init__("FiberWeave 智能设计工作台（预览）", iface.mainWindow())
        apply_theme(self)
        self.setObjectName("FiberWeaveEngineeringWorkspacePreview")
        self.iface = iface
        self.session = EngineeringWorkspaceSession()
        self._confirm_callback = confirm_callback
        self._review_input_callback = review_input_callback
        self.owned_layer_ids: list[str] = []
        self.source_layer_ids: list[str] = []
        self.candidate_layer_ids: list[str] = []
        self._candidate_layer_keys: dict[str, str] = {}
        self._selection_callbacks: list[tuple[object, object]] = []
        self._map_selection_guard = False
        self.last_draft_path: str | None = None

        body = QWidget()
        layout = QVBoxLayout(body)
        self.banner = QLabel(
            "智能设计测试预览 · NOT_PUBLISHED · 非施工级 · 源场勘只读\n"
            "候选方案需要人工审核；不会修改源 GIS。"
        )
        self.banner.setWordWrap(True)
        set_role(self.banner, 'status')
        layout.addWidget(self.banner)
        controls = QHBoxLayout()
        open_button = QPushButton("打开工程工作区…")
        open_button.clicked.connect(self._choose_workspace)
        controls.addWidget(open_button)
        self.option_combo = QComboBox()
        self.option_combo.currentIndexChanged.connect(self._option_changed)
        controls.addWidget(self.option_combo)
        layout.addLayout(controls)

        self.tabs = QTabWidget()
        self.overview_text = QPlainTextEdit()
        self.options_text = QPlainTextEdit()
        self.map_tab = QWidget()
        map_layout = QVBoxLayout(self.map_tab)
        self.candidate_list = QListWidget()
        self.candidate_list.currentRowChanged.connect(self._candidate_changed)
        map_layout.addWidget(self.candidate_list)
        self.evidence_text = QPlainTextEdit()
        self.version_text = QPlainTextEdit()
        for editor in (
            self.overview_text,
            self.options_text,
            self.evidence_text,
            self.version_text,
        ):
            editor.setReadOnly(True)
        for name, widget in zip(
            self.TAB_NAMES,
            (
                self.overview_text,
                self.options_text,
                self.map_tab,
                self.evidence_text,
                self.version_text,
            ),
        ):
            self.tabs.addTab(widget, name)
        layout.addWidget(self.tabs)

        action_row = QHBoxLayout()
        self.action_buttons = {}
        for action, label in (
            ("ACCEPT", "接受"),
            ("REJECT", "拒绝"),
            ("NEEDS_INFORMATION", "待补资料"),
            ("UNDO", "撤销"),
        ):
            button = QPushButton(label)
            button.clicked.connect(
                lambda *_, selected_action=action: self._review_action(
                    selected_action
                )
            )
            action_row.addWidget(button)
            self.action_buttons[action] = button
            button.setEnabled(False)
        self.draft_button = QPushButton("创建不可变草案")
        self.draft_button.clicked.connect(self._create_draft)
        self.draft_button.setEnabled(False)
        action_row.addWidget(self.draft_button)
        self.open_draft_button = QPushButton("打开草案目录")
        self.open_draft_button.setEnabled(False)
        self.open_draft_button.clicked.connect(self._open_draft_directory)
        action_row.addWidget(self.open_draft_button)
        layout.addLayout(action_row)

        self.status = QLabel("请选择工程工作区。")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.setWidget(body)
        self.setMinimumWidth(720)

    def _confirm_discard(self) -> bool:
        return self._confirm(
            "discard",
            "存在尚未确认应用的影响预览。放弃预览并关闭工作台？",
        )

    def _confirm(self, kind: str, message: str) -> bool:
        if self._confirm_callback is not None:
            return bool(self._confirm_callback(kind, message))
        from qgis.PyQt.QtWidgets import QMessageBox

        answer = QMessageBox.question(
            self,
            "FiberWeave 影响确认",
            message,
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        return answer == QMessageBox.Yes

    def _choose_workspace(self):
        path = QFileDialog.getExistingDirectory(self, "选择 FiberWeave 工程工作区")
        if path:
            self.load_workspace(path)

    def load_workspace(self, path) -> bool:
        try:
            if not self.session.load(path, confirm_discard=self._confirm_discard):
                self.status.setText("已取消重载；旧工作区、选择和图层保持不变。")
                return False
        except Exception as exc:
            self.status.setText(f"工作区加载被阻断，旧会话保持不变：{exc}")
            return False
        self.clear_owned_layers()
        self._load_layers()
        self._fill_options()
        self._fill_candidates()
        self._render()
        self.status.setText("工作区已校验；源场勘只读，候选操作需预览后确认。")
        return True

    def _fill_options(self) -> None:
        options = self.session.options()
        selected = self.session.overview()["selected_option_key"]
        self.option_combo.blockSignals(True)
        try:
            self.option_combo.clear()
            selected_index = 0
            for index, option in enumerate(options):
                label = f"{option['option_key']} · 排名 {option['rank'] or '—'}"
                self.option_combo.addItem(label, option["option_key"])
                if option["option_key"] == selected:
                    selected_index = index
            if options:
                self.option_combo.setCurrentIndex(selected_index)
        finally:
            self.option_combo.blockSignals(False)

    def _fill_candidates(self) -> None:
        self.candidate_list.blockSignals(True)
        self.candidate_list.clear()
        for candidate in self.session.candidates():
            self.candidate_list.addItem(
                f"{candidate['candidate_id']} · {candidate['design_status']}"
            )
            item = self.candidate_list.item(self.candidate_list.count() - 1)
            item.setData(Qt.UserRole, candidate["candidate_id"])
        self.candidate_list.blockSignals(False)
        if self.candidate_list.count():
            self.candidate_list.setCurrentRow(0)

    def _option_changed(self, index: int) -> None:
        if index < 0 or not self.session.loaded:
            return
        option_key = self.option_combo.itemData(index)
        current = self.session.overview()["selected_option_key"]
        if option_key != current and not self._allow_pending_navigation():
            self._restore_option_combo(str(current))
            self.status.setText("已取消切换；未应用的影响预览保持不变。")
            return
        self.session.select_option(option_key)
        self._update_candidate_filters()
        self._fill_candidates()
        self._render()

    def _candidate_changed(self, row: int) -> None:
        if row < 0 or not self.session.loaded:
            return
        candidate_id = self.candidate_list.item(row).data(Qt.UserRole)
        current_payload = self.session.payload()
        current_id = (
            current_payload["candidate_key"]["candidate_id"]
            if current_payload is not None
            else None
        )
        if candidate_id != current_id and not self._allow_pending_navigation():
            self._restore_candidate_list(current_id)
            self.status.setText("已取消切换；未应用的影响预览保持不变。")
            return
        try:
            self.session.select_candidate(candidate_id)
        except ValueError:
            return
        self._zoom_and_flash(candidate_id)
        self._render()

    def _allow_pending_navigation(self) -> bool:
        if not self.session.has_pending_preview:
            return True
        if not self._confirm(
            "discard",
            "切换方案或对象将放弃尚未应用的影响预览，是否继续？",
        ):
            return False
        self.session.discard_preview()
        return True

    def _restore_option_combo(self, option_key: str) -> None:
        self.option_combo.blockSignals(True)
        try:
            for index in range(len(self.session.options())):
                if self.option_combo.itemData(index) == option_key:
                    self.option_combo.setCurrentIndex(index)
                    return
        finally:
            self.option_combo.blockSignals(False)

    def _restore_candidate_list(self, candidate_id: object) -> None:
        self.candidate_list.blockSignals(True)
        try:
            for row in range(self.candidate_list.count()):
                if self.candidate_list.item(row).data(Qt.UserRole) == candidate_id:
                    self.candidate_list.setCurrentRow(row)
                    return
        finally:
            self.candidate_list.blockSignals(False)

    def _render(self) -> None:
        if not self.session.loaded:
            return
        self.overview_text.setPlainText(_text(self.session.overview()))
        self.options_text.setPlainText(_text(self.session.options()))
        payload = self.session.payload()
        self.evidence_text.setPlainText(_text(payload or {}))
        self.version_text.setPlainText(
            _text(
                {
                    "workspace_state": self.session.overview()["workspace_state"],
                    "publication_status": "NOT_PUBLISHED",
                    "construction_grade": False,
                }
            )
        )
        self._update_action_state()

    def _update_action_state(self) -> None:
        payload = self.session.payload() if self.session.loaded else None
        has_candidate = payload is not None
        self.action_buttons["ACCEPT"].setEnabled(
            has_candidate and not _candidate_hard_blocked(payload)
        )
        for action in ("REJECT", "NEEDS_INFORMATION", "UNDO"):
            self.action_buttons[action].setEnabled(has_candidate)
        approved = (
            [
                item
                for item in self.session.candidates()
                if item["design_status"] == "APPROVED"
            ]
            if self.session.loaded
            else []
        )
        self.draft_button.setEnabled(bool(approved))

    def _collect_review_input(self, action: str) -> dict[str, object] | None:
        if self._review_input_callback is not None:
            return self._review_input_callback(action)
        from qgis.PyQt.QtWidgets import QInputDialog

        actor, ok = QInputDialog.getText(self, "审核信息", "审核人：")
        if not ok or not actor.strip():
            return None
        reason, ok = QInputDialog.getMultiLineText(
            self, "审核信息", "理由/依据："
        )
        if not ok or not reason.strip():
            return None
        result: dict[str, object] = {
            "actor": actor.strip(),
            "reason": reason.strip(),
        }
        if action == "NEEDS_INFORMATION":
            missing, ok = QInputDialog.getText(
                self, "待补资料", "缺失资料（用逗号分隔）："
            )
            if not ok or not missing.strip():
                return None
            role, ok = QInputDialog.getText(self, "待补资料", "责任角色：")
            if not ok or not role.strip():
                return None
            result["missing_information"] = [
                item.strip()
                for item in missing.replace("，", ",").split(",")
                if item.strip()
            ]
            result["responsible_role"] = role.strip()
        return result

    def _review_action(self, action: str) -> None:
        if not self.session.loaded:
            return
        details = self._collect_review_input(action)
        if details is None:
            return
        try:
            if action == "UNDO":
                transaction = self.session.undo(
                    actor=str(details["actor"]),
                    reason=str(details["reason"]),
                )
                self.status.setText(
                    f"已撤销决定：{transaction.get('decision_id', 'UNKNOWN')}"
                )
            else:
                preview = self.session.preview_action(
                    action,
                    actor=str(details["actor"]),
                    reason=str(details["reason"]),
                    missing_information=(
                        details.get("missing_information", ())
                        if action == "NEEDS_INFORMATION"
                        else ()
                    ),
                    responsible_role=(
                        details.get("responsible_role")
                        if action == "NEEDS_INFORMATION"
                        else None
                    ),
                )
                message = "请确认以下影响预览：\n\n" + _text(preview.transaction)
                if not self._confirm("apply", message):
                    self.status.setText("已保留影响预览，尚未写入审核日志。")
                    return
                transaction = self.session.apply_action(preview)
                self.status.setText(
                    f"审核决定已写入：{transaction.get('decision_id', 'UNKNOWN')}"
                )
            self._fill_candidates()
            self._render()
        except Exception as exc:
            self.status.setText(f"审核操作未执行：{exc}")

    def _create_draft(self) -> None:
        details = self._collect_review_input("DRAFT")
        if details is None:
            return
        selected = [
            item["candidate_id"]
            for item in self.session.candidates()
            if item["design_status"] == "APPROVED"
        ]
        try:
            manifest = self.session.create_draft(
                selected, actor=str(details["actor"])
            )
        except Exception as exc:
            self.status.setText(f"草案创建被阻断：{exc}")
            return
        self.last_draft_path = str(manifest["draft_path"])
        self.open_draft_button.setEnabled(True)
        self.version_text.setPlainText(_text(manifest))
        self.status.setText(
            f"已创建不可变草案 {manifest.get('version_id', 'UNKNOWN')}，仍为非施工级。"
        )

    def _open_draft_directory(self) -> None:
        if not self.last_draft_path:
            return
        from qgis.PyQt.QtCore import QUrl
        from qgis.PyQt.QtGui import QDesktopServices

        QDesktopServices.openUrl(QUrl.fromLocalFile(self.last_draft_path))

    def _load_layers(self) -> None:
        project = QgsProject.instance()
        for spec in self.session.layer_specs():
            uri = spec["path"]
            if spec.get("layer_name"):
                uri = f"{uri}|layername={spec['layer_name']}"
            display_name = (
                "逻辑关系（非施工路由）"
                if spec["key"] == "candidate_assignments"
                else (
                    "场勘建筑 IMB（只读）"
                    if spec["role"] == "SOURCE_FACTS"
                    else spec["key"]
                )
            )
            layer = QgsVectorLayer(uri, display_name, "ogr")
            if not layer.isValid():
                continue
            if hasattr(layer, "setReadOnly"):
                layer.setReadOnly(True)
            if spec.get("subset_filter"):
                layer.setSubsetString(spec["subset_filter"])
            project.addMapLayer(layer)
            self.owned_layer_ids.append(layer.id())
            if spec["role"] == "SOURCE_FACTS":
                self.source_layer_ids.append(layer.id())
                callback = lambda *args, current=layer: self._source_selection_changed(
                    current
                )
                layer.selectionChanged.connect(callback)
                self._selection_callbacks.append((layer, callback))
            else:
                self.candidate_layer_ids.append(layer.id())
                self._candidate_layer_keys[layer.id()] = spec["key"]
                if spec["key"] == "candidate_assignments" and hasattr(
                    layer, "setCustomProperty"
                ):
                    layer.setCustomProperty(
                        "fiberweave/layer_semantics", "LOGICAL_RELATION"
                    )
                    layer.setCustomProperty("fiberweave/construction_route", False)
                    self._style_logical_relation(layer)
                callback = lambda *args, current=layer: self._map_selection_changed(
                    current
                )
                layer.selectionChanged.connect(callback)
                self._selection_callbacks.append((layer, callback))

    @staticmethod
    def _style_logical_relation(layer) -> None:
        if not hasattr(layer, "renderer"):
            return
        try:
            from qgis.PyQt.QtGui import QColor

            renderer = layer.renderer()
            symbol = renderer.symbol() if renderer is not None else None
            if symbol is None:
                return
            symbol.setColor(QColor("#8E5AB5"))
            if hasattr(symbol, "setWidth"):
                symbol.setWidth(0.55)
            symbol_layer = symbol.symbolLayer(0)
            if symbol_layer is not None and hasattr(symbol_layer, "setPenStyle"):
                symbol_layer.setPenStyle(Qt.DashLine)
            if hasattr(layer, "triggerRepaint"):
                layer.triggerRepaint()
        except (AttributeError, RuntimeError, TypeError):
            # The semantic custom property remains authoritative when a provider
            # does not expose a mutable renderer (for example a non-spatial table).
            return

    def _update_candidate_filters(self) -> None:
        specs = {
            spec["key"]: spec
            for spec in self.session.layer_specs()
            if spec["role"] == "CANDIDATE"
        }
        project = QgsProject.instance()
        for layer_id in self.candidate_layer_ids:
            layer = project.mapLayer(layer_id)
            if layer is None:
                continue
            layer_key = self._candidate_layer_keys.get(layer_id)
            if layer_key in specs:
                layer.setSubsetString(specs[layer_key]["subset_filter"])

    def _feature_ids(self, layer, candidate_id: str) -> list[object]:
        if not hasattr(layer, "getFeatures"):
            return [candidate_id]
        feature_ids = []
        for feature in layer.getFeatures():
            try:
                if feature["stable_id"] == candidate_id:
                    feature_ids.append(feature.id())
            except (KeyError, TypeError):
                continue
        return feature_ids

    def _zoom_and_flash(self, candidate_id: str) -> None:
        project = QgsProject.instance()
        canvas = self.iface.mapCanvas()
        for layer_id in self.candidate_layer_ids:
            layer = project.mapLayer(layer_id)
            if layer is None:
                continue
            ids = self._feature_ids(layer, candidate_id)
            if ids:
                if hasattr(layer, "selectByIds"):
                    self._map_selection_guard = True
                    try:
                        layer.selectByIds(ids)
                    finally:
                        self._map_selection_guard = False
                if hasattr(canvas, "zoomToSelected"):
                    canvas.zoomToSelected(layer)
                if hasattr(canvas, "flashFeatureIds"):
                    canvas.flashFeatureIds(layer, ids)
                return

    def _map_selection_changed(self, layer) -> None:
        if self._map_selection_guard:
            return
        selected = layer.selectedFeatures()
        if not selected:
            return
        try:
            candidate_id = selected[0]["stable_id"]
        except (KeyError, TypeError):
            return
        for row in range(self.candidate_list.count()):
            if self.candidate_list.item(row).data(Qt.UserRole) == candidate_id:
                self._map_selection_guard = True
                try:
                    self.candidate_list.setCurrentRow(row)
                finally:
                    self._map_selection_guard = False
                return

    def _source_selection_changed(self, layer) -> None:
        if self._map_selection_guard:
            return
        selected = layer.selectedFeatures()
        if not selected:
            return
        try:
            premise_id = str(selected[0]["CODE"]).strip()
        except (KeyError, TypeError):
            return
        assignments = self.session.premise_assignments(premise_id)
        if not assignments:
            self.status.setText(f"建筑 {premise_id} 在当前方案中没有候选服务关系。")
            return
        box_id = assignments[0]["box_candidate_id"]
        for row in range(self.candidate_list.count()):
            if self.candidate_list.item(row).data(Qt.UserRole) == box_id:
                self.candidate_list.setCurrentRow(row)
                payload = self.session.payload()
                if (
                    payload is None
                    or payload["candidate_key"]["candidate_id"] != box_id
                ):
                    return
                self.status.setText(
                    f"已从建筑 {premise_id} 定位候选盒体 {box_id}；逻辑关系不是施工路由。"
                )
                return

    def clear_owned_layers(self) -> None:
        project = QgsProject.instance()
        for layer, callback in self._selection_callbacks:
            try:
                layer.selectionChanged.disconnect(callback)
            except (RuntimeError, TypeError):
                pass
        self._selection_callbacks.clear()
        for layer_id in list(self.owned_layer_ids):
            if project.mapLayer(layer_id) is not None:
                project.removeMapLayer(layer_id)
        self.owned_layer_ids.clear()
        self.source_layer_ids.clear()
        self.candidate_layer_ids.clear()
        self._candidate_layer_keys.clear()

    def confirm_close(self) -> bool:
        return not self.session.has_pending_preview or self._confirm_discard()

    def request_close(self, *, already_confirmed: bool = False) -> bool:
        if not already_confirmed and not self.confirm_close():
            return False
        if not self.session.close(confirm_discard=lambda: True):
            return False
        self.clear_owned_layers()
        return True

    def closeEvent(self, event) -> None:
        if self.request_close():
            event.accept()
        else:
            event.ignore()

