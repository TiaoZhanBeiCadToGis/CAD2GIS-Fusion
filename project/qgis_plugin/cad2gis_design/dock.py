"""Qt view of the existing review service; only dock-owned preview layers mutate."""
import json

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (
    QComboBox, QDockWidget, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QMessageBox, QPlainTextEdit, QPushButton,
    QSplitter, QTabWidget, QVBoxLayout, QWidget,
)
from qgis.core import (
    QgsCoordinateReferenceSystem, QgsFeature, QgsGeometry, QgsProject,
    QgsVectorLayer, QgsWkbTypes, QgsLineSymbol,
)
from shapely import from_wkb, to_wkb

from .plugin import ReviewSession
from .workbench.theme import apply_theme, set_role


ACTIONS = {"ACCEPT": "接受", "REJECT": "拒绝", "NEEDS_INFORMATION": "无法判断",
           "MODIFY": "修改", "UNDO": "撤销整个事务"}


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2)


def _label(text=""):
    label = QLabel(text)
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    return label


class DesignReviewDock(QDockWidget):
    def __init__(self, iface, *, confirm_callback=None):
        super().__init__("CAD2GIS 候选审核 · 技术预览", iface.mainWindow())
        apply_theme(self)
        self.setObjectName("CAD2GISDesignReviewTechnicalPreview")
        self.iface = iface
        self.session = ReviewSession()
        self.preview_layer_ids = []
        # Only smoke injects a non-modal callback. Normal UI always asks the user.
        self._confirm_callback = confirm_callback
        body = QWidget()
        layout = QVBoxLayout(body)
        self.banner = _label("技术预览 · 未加载候选包 · NOT_PUBLISHED\n本地内存审核；无正式发布、无多人审批；请勿作为业务验收。")
        set_role(self.banner, 'status')
        layout.addWidget(self.banner)
        files = QHBoxLayout()
        load = QPushButton("载入版本化候选包…")
        load.clicked.connect(self._choose_package)
        save = QPushButton("另存审计 JSON（新文件）…")
        save.clicked.connect(self._choose_audit)
        files.addWidget(load)
        files.addWidget(save)
        layout.addLayout(files)
        self.generate_premise_button = QPushButton("生成住户接入候选…")
        self.generate_premise_button.clicked.connect(self.open_premise_generator)
        layout.addWidget(self.generate_premise_button)
        self.scenario = QComboBox()
        self.scenario.currentIndexChanged.connect(self._scenario_changed)
        layout.addWidget(self.scenario)
        split = QSplitter(Qt.Horizontal)
        navigation = QWidget()
        nav = QVBoxLayout(navigation)
        nav.addWidget(_label("候选列表（仅候选副本）"))
        self.candidates = QListWidget()
        self.candidates.currentRowChanged.connect(self._candidate_changed)
        nav.addWidget(self.candidates)
        buttons = QHBoxLayout()
        self.previous, self.next = QPushButton("前一项"), QPushButton("后一项")
        self.previous.clicked.connect(lambda: self._navigate(-1))
        self.next.clicked.connect(lambda: self._navigate(1))
        buttons.addWidget(self.previous)
        buttons.addWidget(self.next)
        nav.addLayout(buttons)
        nav.addWidget(_label("显式备选（选择不代表批准）"))
        self.alternatives = QListWidget()
        self.alternatives.setMaximumHeight(100)
        nav.addWidget(self.alternatives)
        choose = QPushButton("查看选中备选")
        choose.clicked.connect(self.choose_alternative)
        nav.addWidget(choose)
        split.addWidget(navigation)
        self.tabs = QTabWidget()
        self.details, self.evidence, self.constraints, self.score, self.impact = (
            QPlainTextEdit() for _ in range(5))
        for title, editor in (("详情 / WKB", self.details), ("来源证据", self.evidence),
                              ("约束", self.constraints), ("原始评分", self.score), ("影响预览", self.impact)):
            editor.setReadOnly(True)
            self.tabs.addTab(editor, title)
        split.addWidget(self.tabs)
        split.setStretchFactor(1, 2)
        layout.addWidget(split, 1)
        form = QFormLayout()
        self.actor, self.reason, self.role = QLineEdit(), QLineEdit(), QLineEdit()
        self.actor.setPlaceholderText("手工填写审核人；不自动代签")
        self.reason.setPlaceholderText("手工填写本次理由（必填）")
        self.missing, self.changes = QPlainTextEdit(), QPlainTextEdit()
        self.missing.setMaximumHeight(55)
        self.missing.setPlaceholderText("无法判断时必填，每行一条缺失信息")
        self.changes.setMaximumHeight(75)
        self.changes.setPlaceholderText('{"attributes":{"note":"…"}}；对象可用 proposed_geometry_wkb，关系可用 source_object_id / target_object_id')
        form.addRow("审核人 actor", self.actor)
        form.addRow("理由 reason", self.reason)
        form.addRow("缺失信息", self.missing)
        form.addRow("责任角色", self.role)
        form.addRow("修改字段 JSON", self.changes)
        layout.addLayout(form)
        layout.addWidget(_label("修改只允许 attributes、建议 WKB 或关系端点；禁止 CODE/身份/原几何/状态。\n修改或拒绝会使相关约束失效；本批无重校验入口，不能将其伪造为 PASS。"))
        preview_row = QHBoxLayout()
        self.action_choice = QComboBox()
        for key, label in ACTIONS.items():
            self.action_choice.addItem(label, key)
        preview = QPushButton("仅预览影响（不应用）")
        preview.clicked.connect(lambda: self.preview_action(self.action_choice.currentData()))
        preview_row.addWidget(self.action_choice)
        preview_row.addWidget(preview)
        layout.addLayout(preview_row)
        action_row = QHBoxLayout()
        self.action_buttons = {}
        for key, label in ACTIONS.items():
            button = QPushButton(label)
            button.clicked.connect(lambda checked=False, action=key: self.perform_action(action))
            action_row.addWidget(button)
            self.action_buttons[key] = button
        layout.addLayout(action_row)
        self.status = _label("请选择候选包。所有操作仅在本地内存会话中。")
        layout.addWidget(self.status)
        self.setWidget(body)
        self.setMinimumWidth(680)

    def _confirm(self, kind, message):
        if self._confirm_callback is not None:
            return bool(self._confirm_callback(kind, message))
        dialog = QMessageBox(self)
        dialog.setIcon(QMessageBox.Warning)
        dialog.setWindowTitle("未保存历史" if kind == "discard" else "确认候选审核影响")
        dialog.setTextFormat(Qt.PlainText)
        dialog.setText("存在未保存审核历史。放弃内存会话？请先取消并另存审计。" if kind == "discard"
                       else "仅变更候选副本，不发布。请核对受影响对象与失效约束，再确认操作。")
        dialog.setInformativeText(message[:1800])
        dialog.setDetailedText(message)
        dialog.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
        dialog.setDefaultButton(QMessageBox.No)
        return dialog.exec_() == QMessageBox.Yes

    def _discard(self):
        return self._confirm("discard", "尚有未保存的审核事件；撤销事件也属于历史。关闭/重载将丢弃该内存会话。")

    def _error(self, exc):
        self.status.setText(f"操作阻断（原会话未丢弃）：{exc}")

    def _choose_package(self):
        path = QFileDialog.getExistingDirectory(self, "选择含 run_manifest.json 的候选包目录")
        if path:
            self.load_package(path)

    def open_premise_generator(self):
        from .premise_dialog import PremiseRoutingDialog
        dialog = PremiseRoutingDialog(self)
        dialog.exec_()

    def generate_from_workspace(self, workspace, selected_gap_ids, *, routing_options=None):
        """Create an immutable design package and display it through the review UI."""
        scenario = workspace.generate_drop_scenario(selected_gap_ids, routing_options=routing_options)
        directory = workspace.scenarios_dir / scenario.scenario_id
        if not self.load_package(directory):
            return None
        self._add_premise_candidate_layer(directory, scenario)
        blocked = scenario.metadata.get("blocked_gaps", [])
        self.status.setText(f"已保存 {len(scenario.candidate_objects)} 条住户接入候选，{len(blocked)} 个缺口被阻断。工程验收未完成。目录：{directory}")
        if not scenario.candidate_objects:
            self.details.setPlainText(_json(scenario.to_record()))
            self.constraints.setPlainText(_json({"blocked_gaps": blocked, "route_evaluations": scenario.metadata.get("route_evaluations", {})}))
        return scenario

    def _add_premise_candidate_layer(self, directory, scenario):
        if not scenario.candidate_objects:
            return
        project = QgsProject.instance()
        name = f"住户接入设计候选 / {scenario.scenario_id}"
        if any(layer.customProperty("fiberweave/drop_scenario", "") == scenario.scenario_id for layer in project.mapLayers().values()):
            return
        layer = QgsVectorLayer(str(directory / "proposed_design.gpkg") + "|layername=candidate_objects", name, "ogr")
        if not layer.isValid():
            raise ValueError("候选包已保存，但候选线图层载入失败。")
        layer.setReadOnly(True)
        layer.setCustomProperty("fiberweave/drop_scenario", scenario.scenario_id)
        layer.renderer().setSymbol(QgsLineSymbol.createSimple({"line_color": "230,138,0,255", "line_width": "0.8", "line_style": "dash"}))
        group = project.layerTreeRoot().findGroup("住户接入设计候选（待审核）")
        if group is None:
            group = project.layerTreeRoot().addGroup("住户接入设计候选（待审核）")
        project.addMapLayer(layer, False)
        group.addLayer(layer)

    def _choose_audit(self):
        path, _ = QFileDialog.getSaveFileName(self, "审计另存为全新 JSON（拒绝覆盖）", "", "JSON (*.json)")
        if path:
            self.save_audit(path)

    def load_package(self, path):
        try:
            if not self.session.load(path, confirm_discard=self._discard):
                self.status.setText("已取消重载，旧会话和预览保留。")
                return False
        except Exception as exc:
            self._error(exc)
            return False
        self.clear_preview()
        self.scenario.blockSignals(True)
        self.scenario.clear()
        for scenario in self.session.scenarios():
            self.scenario.addItem(scenario["scenario_id"], scenario["scenario_id"])
        self.scenario.blockSignals(False)
        self.status.setText("候选包已校验载入；只读输入事实，审核操作需显式确认。")
        self._fill_candidates()
        return True

    def _fill_candidates(self):
        self.candidates.blockSignals(True)
        self.candidates.clear()
        if self.session.scenario_id is not None:
            for candidate in self.session.issues(self.session.scenario_id):
                self.candidates.addItem(f'{candidate["candidate_id"]} · {candidate["design_status"]}')
                self.candidates.item(self.candidates.count() - 1).setData(Qt.UserRole, candidate["candidate_id"])
            for row in range(self.candidates.count()):
                if self.candidates.item(row).data(Qt.UserRole) == self.session.candidate_id:
                    self.candidates.setCurrentRow(row)
        self.candidates.blockSignals(False)
        self._render()

    def _scenario_changed(self, index):
        if index >= 0:
            self.session.select(self.scenario.itemData(index))
            self._fill_candidates()

    def _candidate_changed(self, row):
        if row >= 0:
            self.session.select(self.session.scenario_id, self.candidates.item(row).data(Qt.UserRole))
            self._render()

    def _navigate(self, direction):
        if self.session.navigate(direction):
            self._fill_candidates()

    def choose_alternative(self):
        item = self.alternatives.currentItem()
        if item is not None:
            self.session.select(self.session.scenario_id, item.data(Qt.UserRole))
            self._fill_candidates()

    def _render(self):
        self.clear_preview()
        self.alternatives.clear()
        self.impact.clear()
        payload = self.session.payload()
        snapshot = self.session.snapshot() if self.session.loaded else None
        self.banner.setText("技术预览 · " + (snapshot["sample_kind"] if snapshot else "未加载")
            + " · NOT_PUBLISHED\n无正式发布 / 无多人审批 / 非 GIS 签字验收\n"
            + ("输入 / 规则版本：" + "; ".join(f'{s["scenario_id"]}: {s["input_version"]} / {s["rule_version"]}'
                for s in self.session.scenarios()) if snapshot else "")
            + ("\n有未保存历史" if self.session.dirty else ""))
        if not payload:
            for editor in (self.details, self.evidence, self.constraints, self.score):
                editor.setPlainText("没有候选；不生成虚构对象。")
            return
        self.details.setPlainText(_json({key: payload[key] for key in (
            "scenario", "candidate", "revision", "map_allowed", "output_crs")}))
        self.evidence.setPlainText(_json(payload["evidence"]))
        self.constraints.setPlainText(_json(payload["constraints"]))
        self.score.setPlainText(payload["score_note"] + "\n" + _json(payload["score"]))
        for candidate in payload["alternatives"]:
            self.alternatives.addItem(f'{candidate["candidate_id"]} · {candidate["design_status"]}')
            self.alternatives.item(self.alternatives.count() - 1).setData(Qt.UserRole, candidate["candidate_id"])
        try:
            self.show_preview(payload)
        except Exception as exc:
            self.status.setText(f"地图预览不可用；保留文字/WKB：{exc}")

    def clear_preview(self):
        project = QgsProject.instance()
        owned, self.preview_layer_ids = self.preview_layer_ids, []
        for layer_id in owned:
            if project.mapLayer(layer_id) is not None:
                project.removeMapLayer(layer_id)

    def show_preview(self, payload, *, candidate=None):
        self.clear_preview()
        if not payload["map_allowed"]:
            return  # RELATIVE_SPACE is NEVER overlaid, regardless of GDAL LOCAL_CS units.
        crs = QgsCoordinateReferenceSystem(payload["output_crs"])
        if not crs.isValid():
            raise ValueError("调用方 CRS 无法在 QGIS 解析；未推断/替换 CRS")
        record = payload["candidate"] if candidate is None else candidate
        layers = []
        for field, title, color in (("original_geometry_wkb", "原几何", "#666666"),
                                     ("proposed_geometry_wkb", "建议几何", "#e68a00")):
            if not record.get(field):
                continue
            geometry = QgsGeometry()
            # Model WKB can be EWKB; convert to ISO without dropping Z or M.
            raw = to_wkb(from_wkb(record[field]), flavor="iso")
            geometry.fromWkb(bytes(raw))
            if geometry.isNull():
                raise ValueError("无法读取候选 WKB")
            if geometry.isEmpty():
                continue
            if geometry.type() == QgsWkbTypes.UnknownGeometry:
                raise ValueError("集合几何仅支持文字/WKB 查看")
            layer = QgsVectorLayer(QgsWkbTypes.displayString(geometry.wkbType()),
                                   f"候选技术预览 / {payload['candidate_id']} / {title}", "memory")
            layer.setCrs(crs)
            feature = QgsFeature()
            feature.setGeometry(geometry)
            if not layer.isValid() or not layer.dataProvider().addFeatures([feature])[0]:
                raise ValueError("内存预览层创建失败")
            layer.updateExtents()
            layer.renderer().symbol().setColor(QColor(color))
            layers.append(layer)
        for layer in layers:
            QgsProject.instance().addMapLayer(layer)
            self.preview_layer_ids.append(layer.id())

    def preview_action(self, action):
        try:
            self.action_choice.setCurrentIndex(self.action_choice.findData(action))
            proposal = self.session.prepare(action, actor=self.actor.text(), reason=self.reason.text(),
                changes_json=self.changes.toPlainText(),
                missing_information=[line.strip() for line in self.missing.toPlainText().splitlines() if line.strip()]
                    if action == "NEEDS_INFORMATION" else None,
                responsible_role=self.role.text() if action == "NEEDS_INFORMATION" else None)
            summary = {"操作": ACTIONS[action], "候选": proposal.impact["candidate_id"],
                       "受影响候选": proposal.impact["affected_object_ids"],
                       "约束失效候选": proposal.impact["invalidated_candidate_ids"],
                       "必须重校验": proposal.impact["requires_revalidation"],
                       "当前修订": proposal.revision}
            self.impact.setPlainText("影响摘要（未应用）\n" + _json(summary)
                                    + "\n\n完整事务预览（含前后快照）\n" + _json(proposal.impact))
            self.tabs.setCurrentWidget(self.impact)
            payload = self.session.payload()
            record = next(c for key in ("candidate_objects", "candidate_relations")
                          for c in proposal.impact["after"][key] if c["candidate_id"] == self.session.candidate_id)
            try:
                self.show_preview(payload, candidate=record)
            except Exception as exc:
                self.status.setText(f"影响已计算；地图不可用，仅文字/WKB：{exc}")
            else:
                self.status.setText("仅影响预览，尚未应用。requires_revalidation 表示必须重校验，当前无重校验入口。")
            return proposal
        except Exception as exc:
            self._error(exc)
            return None

    def perform_action(self, action):
        proposal = self.preview_action(action)
        if proposal is None:
            return False
        summary = {key: proposal.impact[key] for key in (
            "action", "candidate_id", "revision", "affected_object_ids", "affected_source_object_ids",
            "invalidated_candidate_ids", "requires_revalidation", "undo_of")}
        if not self._confirm("action", _json(summary) + "\n完整影响：\n" + _json(proposal.impact)):
            self._render()
            self.status.setText("已取消审核操作；内存场景未改变。")
            return False
        try:
            self.session.apply(proposal)
        except Exception as exc:
            self._error(exc)
            return False
        self._fill_candidates()
        self.status.setText("审核已写入内存历史（未发布）；请显式另存新审计 JSON。")
        return True

    def save_audit(self, path):
        try:
            self.session.save_audit(path)
        except Exception as exc:
            self._error(exc)
            return False
        self._render()
        self.status.setText(f"审计快照已另存：{path}；NOT_PUBLISHED，不支持作为会话续载。")
        return True

    def closeEvent(self, event):
        if not self.session.close(confirm_discard=self._discard):
            event.ignore()
            return
        self.clear_preview()
        self.scenario.blockSignals(True)
        self.scenario.clear()
        self.scenario.blockSignals(False)
        self._fill_candidates()
        event.accept()
