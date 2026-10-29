"""Explicit operator inputs for the frozen-evidence customer-drop workflow."""
from pathlib import Path
import json

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDoubleSpinBox, QFileDialog,
    QFormLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QPlainTextEdit, QPushButton, QVBoxLayout,
)
from qgis.core import QgsProject

from cad2gis.design.workspace import DesignWorkspace


class PremiseRoutingDialog(QDialog):
    """Generate only versioned candidate packages; source facts stay immutable."""

    def __init__(self, review_dock):
        super().__init__(review_dock)
        self.review_dock = review_dock
        self.workspace = None
        self.setWindowTitle("住户接入候选 · 源证据约束")
        self.resize(760, 620)
        layout = QVBoxLayout(self)
        note = QLabel("读取转换成果的已冻结源服务归属和承载图。候选线独立保存；端口或工程资料不完整时保留待复核状态。")
        note.setWordWrap(True)
        layout.addWidget(note)
        form = QFormLayout()
        self.directory = QLineEdit()
        project_file = QgsProject.instance().fileName()
        if project_file and (Path(project_file).parent / "conversion_manifest.json").is_file():
            self.directory.setText(str(Path(project_file).parent))
        directory_row = QHBoxLayout()
        directory_row.addWidget(self.directory)
        browse = QPushButton("选择目录…")
        browse.clicked.connect(self.choose_directory)
        directory_row.addWidget(browse)
        form.addRow("转换成果目录", directory_row)
        self.profile = QLineEdit()
        self.profile.setPlaceholderText("可选；使用现有经审核的设计规则")
        profile_row = QHBoxLayout()
        profile_row.addWidget(self.profile)
        choose_profile = QPushButton("选择规则…")
        choose_profile.clicked.connect(self.choose_profile)
        profile_row.addWidget(choose_profile)
        form.addRow("设计规则文件", profile_row)
        self.policy = QComboBox()
        self.policy.addItem("复用优先", "REUSE_FIRST")
        self.policy.addItem("总路径最短（满足已给约束）", "SHORTEST_VALID")
        form.addRow("路径策略", self.policy)
        self.free_span = self._optional_metres()
        self.total_length = self._optional_metres()
        form.addRow("最大自由跨距", self.free_span)
        form.addRow("最大总路径长度", self.total_length)
        layout.addLayout(form)
        analyze = QPushButton("诊断住户接入缺口")
        analyze.clicked.connect(self.analyze)
        layout.addWidget(analyze)
        self.gaps = QListWidget()
        self.gaps.setSelectionMode(QAbstractItemView.ExtendedSelection)
        layout.addWidget(self.gaps, 1)
        self.status = QPlainTextEdit()
        self.status.setReadOnly(True)
        self.status.setMaximumHeight(130)
        layout.addWidget(self.status)
        buttons = QHBoxLayout()
        select_all = QPushButton("选择全部可路由缺口")
        select_all.clicked.connect(self.gaps.selectAll)
        self.generate = QPushButton("生成选中住户候选线")
        self.generate.setEnabled(False)
        self.generate.clicked.connect(self.generate_candidates)
        close = QPushButton("关闭")
        close.clicked.connect(self.reject)
        for button in (select_all, self.generate, close):
            buttons.addWidget(button)
        layout.addLayout(buttons)
        self.directory.textChanged.connect(self.invalidate_input)
        self.profile.textChanged.connect(self.invalidate_input)

    @staticmethod
    def _optional_metres():
        widget = QDoubleSpinBox()
        widget.setDecimals(2)
        widget.setRange(-1, 10000000)
        widget.setSpecialValueText("未设置")
        widget.setValue(-1)
        widget.setSuffix(" m")
        widget.setToolTip("操作人明确输入的设计上限；未设置时不会推定标准阈值，也不代表已工程验收。")
        return widget

    def invalidate_input(self, *_):
        self.workspace = None
        self.generate.setEnabled(False)
        self.gaps.clear()

    def choose_directory(self):
        path = QFileDialog.getExistingDirectory(self, "选择含 conversion_manifest.json 的转换成果目录")
        if path:
            self.directory.setText(path)

    def choose_profile(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择经审核的设计规则", "", "YAML (*.yaml *.yml)")
        if path:
            self.profile.setText(path)

    def routing_options(self):
        options = {"route_policy": self.policy.currentData()}
        for key, widget in (("max_free_span_m", self.free_span), ("max_total_length_m", self.total_length)):
            if widget.value() >= 0:
                options[key] = widget.value()
        return options

    def analyze(self):
        self.generate.setEnabled(False)
        self.gaps.clear()
        self.workspace = None
        try:
            if not self.directory.text().strip():
                raise ValueError("请选择转换成果目录。")
            workspace = DesignWorkspace.open(
                self.directory.text().strip(), profile_path=self.profile.text().strip() or None,
            )
            inventory = workspace.analyze()
            selected = [gap for gap in inventory.gaps if gap.kind.value == "UNCONNECTED_PREMISE"]
            for gap in selected:
                item = QListWidgetItem(" / ".join(gap.object_ids))
                item.setData(Qt.UserRole, gap.gap_id)
                self.gaps.addItem(item)
            self.workspace = workspace
            self.generate.setEnabled(bool(selected))
            self.status.setPlainText(json.dumps({
                "可选择住户缺口": len(selected),
                "其他缺口": [{"kind": gap.kind.value, "objects": list(gap.object_ids), "summary": gap.summary}
                           for gap in inventory.gaps if gap.kind.value != "UNCONNECTED_PREMISE"],
            }, ensure_ascii=False, indent=2))
        except Exception as exc:
            self.status.setPlainText("无法生成，请补充所需资料：" + str(exc))

    def generate_candidates(self):
        try:
            if self.workspace is None:
                raise ValueError("请先诊断当前转换成果。")
            selected = [item.data(Qt.UserRole) for item in self.gaps.selectedItems()]
            if not selected:
                raise ValueError("请选择要生成候选线的住户缺口。")
            result = self.review_dock.generate_from_workspace(
                self.workspace, selected, routing_options=self.routing_options(),
            )
            if result is not None:
                self.accept()
        except Exception as exc:
            self.status.setPlainText("生成阻断：" + str(exc))
