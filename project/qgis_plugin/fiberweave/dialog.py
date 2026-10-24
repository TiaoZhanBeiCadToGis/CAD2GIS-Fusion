"""FiberWeave conversion workbench for QGIS Desktop."""

from __future__ import annotations

import os
import json
import sys
import uuid
from html import escape
from datetime import datetime
from pathlib import Path

from qgis.PyQt.QtCore import QSettings, QTimer, QUrl, QProcess, QProcessEnvironment, Qt, pyqtSignal
from qgis.PyQt.QtGui import QDesktopServices
from qgis.PyQt.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout,
    QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QProgressBar,
    QPushButton, QTextBrowser, QVBoxLayout, QWidget, QApplication, QPlainTextEdit, QScrollArea, QSizePolicy,
)
from qgis.core import QgsApplication

from .adapter import PluginConversionRequest
from .bootstrap import EngineNotFoundError, prepare_engine_imports, resolve_engine_root, restore_engine_root
from .demo_data import ensure_demo_dxf
from .presenter import load_conversion_review, load_delivery, locate_delivery
from .quality import build_quality_snapshot, profile_summary
from .runtime import default_worker_python
from .task import ConversionTask
from .responsive import FlowLayout, PathEdit


class FiberWeaveDialog(QDialog):
    conversionStateChanged = pyqtSignal(bool)
    SETTINGS_PREFIX = "FiberWeave/CAD2GIS"

    def __init__(self, iface):
        super().__init__(iface.mainWindow())
        self.iface = iface
        self.task = None
        self._closing = False
        self._inspection = None
        self._model_probe = None
        self._last_input = ""
        self._inspection_token = 0
        self._inspected_path = None
        self.last_result = None
        self.last_presentation = None
        self.settings = QSettings()
        self.setWindowTitle("FiberWeave — 可读，可审，可设计")
        # Conversion can be opened directly from the plugin menu, before the
        # workbench has made the bundled engine importable.
        prepare_engine_imports()
        from qgis_plugin.cad2gis_design.workbench.theme import apply_theme
        apply_theme(self)
        self.setMinimumSize(560, 620)
        self.resize(920, 780)
        self._build_ui()
        self._restore_settings()
        self._inspect_input()
        self._refresh_models()

    @staticmethod
    def _row(widget: QLineEdit, button: QPushButton) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(widget)
        layout.addWidget(button, 0, Qt.AlignRight)
        return container

    def _build_ui(self) -> None:
        header = QLabel(
            "<h2 style='margin:0'>FiberWeave</h2>"
            "<div style='color:#176a64;font-size:20px'>可读，可审，可设计。</div>"
            "<div style='color:#52666e;margin-top:4px'>识别图纸 → 转换网络 → 审查问题 → 辅助设计 → 复核交付</div>"
        )
        header.setWordWrap(True)
        header.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        source_box = QGroupBox("输入与证据配置")
        source_form = QFormLayout(source_box)
        self.input_edit = PathEdit()
        self.input_edit.editingFinished.connect(self._inspect_input)
        self.input_edit.textChanged.connect(self._invalidate_inspection)
        input_button = QPushButton("选择 CAD")
        input_button.clicked.connect(self._browse_input)
        demo_button = QPushButton("载入离线演示")
        demo_button.clicked.connect(self._load_demo)
        input_actions = QWidget()
        input_layout = QVBoxLayout(input_actions)
        input_layout.setContentsMargins(0, 0, 0, 0)
        input_layout.addWidget(self.input_edit)
        input_buttons = FlowLayout()
        input_buttons.addWidget(input_button)
        input_buttons.addWidget(demo_button)
        input_layout.addLayout(input_buttons)
        source_form.addRow("DWG / DXF", input_actions)
        self.profile_edit = PathEdit()
        profile_button = QPushButton("选择 YAML")
        profile_button.clicked.connect(self._browse_profile)
        source_form.addRow("语义配置（可选）", self._row(self.profile_edit, profile_button))
        self.profile_edit.setToolTip("图纸级语义 profile YAML；留空时按图纸证据自动识别。")
        crs_row = QWidget()
        crs_layout = QFormLayout(crs_row)
        crs_layout.setRowWrapPolicy(QFormLayout.WrapLongRows)
        crs_layout.setContentsMargins(0, 0, 0, 0)
        self.source_epsg = QLineEdit()
        self.source_epsg.setPlaceholderText("未知则留空")
        self.target_epsg = QLineEdit()
        self.target_epsg.setPlaceholderText("留空按图纸证据策略")
        crs_layout.addRow("源 EPSG", self.source_epsg)
        crs_layout.addRow("目标 EPSG", self.target_epsg)
        source_form.addRow("坐标参考系", crs_row)
        self.crs_note = QLabel("选择图纸后读取内嵌坐标声明；未知保持空白")
        self.crs_note.setWordWrap(True)
        source_form.addRow(self.crs_note)

        output_box = QGroupBox("运行与交付")
        output_form = QFormLayout(output_box)
        self.output_edit = PathEdit()
        output_button = QPushButton("选择目录")
        output_button.clicked.connect(self._browse_output)
        output_form.addRow("输出目录", self._row(self.output_edit, output_button))
        self.format_combo = QComboBox()
        self.format_combo.addItem("GeoPackage + 八层 Shape（推荐）", "gpkg")
        self.format_combo.addItem("八层 Shapefile", "shapefile")
        self.format_combo.addItem("单文件 GeoJSON（调试）", "geojson")
        output_form.addRow("输出模式", self.format_combo)
        self.basemap_combo = QComboBox()
        self.basemap_combo.addItem("自动（有可靠 CRS 时加入）", "auto")
        self.basemap_combo.addItem("加入在线街道图与卫星图", "on")
        self.basemap_combo.addItem("不加入在线底图", "off")
        self.basemap_combo.setToolTip(
            "底图是标准 QGIS 工程的显示层，不参与 CAD 语义推断。"
            "断网时八个本地业务层仍可正常演示。"
        )
        output_form.addRow("QGIS 底图", self.basemap_combo)
        self.python_edit = PathEdit(default_worker_python())
        python_button = QPushButton("选择 Python")
        python_button.clicked.connect(self._browse_python)
        output_form.addRow("Worker Python", self._row(self.python_edit, python_button))
        self.engine_edit = PathEdit()
        engine_button = QPushButton("选择引擎目录")
        engine_button.clicked.connect(self._browse_engine)
        output_form.addRow("CAD2GIS 引擎", self._row(self.engine_edit, engine_button))
        option_row = QWidget()
        option_layout = QVBoxLayout(option_row)
        option_layout.setContentsMargins(0, 0, 0, 0)
        self.llm_check = QCheckBox("低置信样本启用 LLM")
        self.llm_check.setToolTip("使用所选本地或 API 模型；不可用时保留规则结果。API 模式会向所填服务发送待核验对象的语义证据。源类型与几何核验通过才接受；仅未解决源语义和显式复核候选调用模型；映射建议可定位、导出，未经人工审核不会变为规则。")
        self.llm_check.toggled.connect(self._update_llm_status)
        self.load_check = QCheckBox("完成后打开标准 QGIS 工程\n（替换当前工程）")
        self.load_check.setChecked(True)
        option_layout.addWidget(self.llm_check)
        option_layout.addWidget(self.load_check)
        option_layout.addStretch(1)
        output_form.addRow("选项", option_row)
        self.model_combo = QComboBox()
        self.model_combo.addItem("Qwen3 1.7B", "qwen3:1.7b")
        refresh_models = QPushButton("检测本地模型")
        refresh_models.clicked.connect(self._refresh_models)
        output_form.addRow("离线模型", self._row(self.model_combo, refresh_models))
        install_help = QPushButton("安装 Ollama / 下载模型指南")
        install_help.clicked.connect(self._show_model_installation)
        output_form.addRow("首次使用 LLM", install_help)
        self.provider_combo = QComboBox()
        self.provider_combo.addItem("本地 Ollama", "ollama")
        self.provider_combo.addItem("API 模型（发送待核验对象证据）", "api")
        output_form.addRow("模型来源", self.provider_combo)
        self.api_box = QGroupBox('转换 API 连接')
        api_form = QFormLayout(self.api_box)
        self.api_url = QLineEdit(os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1"))
        self.api_key = QLineEdit()
        self.api_key.setEchoMode(QLineEdit.Password)
        self.api_key.setPlaceholderText("留空使用此服务的环境配置；不会保存密钥")
        self.api_model = QComboBox()
        self.api_model.setEditable(True)
        self.api_model.setEditText(os.environ.get("OPENAI_MODEL", ""))
        api_form.addRow("Base URL", self.api_url)
        api_form.addRow("API Key", self.api_key)
        api_form.addRow("模型 ID", self.api_model)
        api_buttons = QHBoxLayout()
        self.api_list_button, self.api_test_button = QPushButton("读取可用模型"), QPushButton("真实调用测试")
        api_buttons.addWidget(self.api_list_button)
        api_buttons.addWidget(self.api_test_button)
        api_form.addRow(api_buttons)
        self.api_status = QLabel("API 与本地模型共用源证据核验；需勾选启用 LLM 才参与转换。")
        self.api_status.setWordWrap(True)
        api_form.addRow(self.api_status)
        output_form.addRow(self.api_box)
        self.api_box.hide()
        self.provider_combo.currentIndexChanged.connect(lambda: self.api_box.setVisible(self.provider_combo.currentData() == "api"))
        self.api_list_button.clicked.connect(lambda: self._api_probe("list"))
        self.api_test_button.clicked.connect(lambda: self._api_probe("test"))
        source_form.addRow("规则匹配", QLabel("图纸族按源证据识别；SHA256 仅授权原图项目事实。新图重新提取变量，缺失项进入复核。"))

        status_box = QGroupBox("质量与 Agent 连接")
        status_form = QFormLayout(status_box)
        self.health_value = QLabel("--")
        self.mapping_value = QLabel("--")
        self.accuracy_value = QLabel("待评测")
        self.accuracy_value.setToolTip(
            "预留人工 Ground Truth 评测接口；未冻结 GT 前不显示准确率。"
        )
        self.llm_status = QLabel()
        self.accuracy_note = QLabel("需冻结人工标注 GT；不会用健康分或映射率代替准确率")
        self.accuracy_note.setWordWrap(True)
        status_form.addRow("结构健康分", self.health_value)
        self.mapping_value.setToolTip("以最终业务要素为分母；派生对象缺少直接源语义记录，需独立审计。此值不是识别失败率或人工准确率。")
        status_form.addRow("源规则直达占比", self.mapping_value)
        status_form.addRow("人工验证准确率", self.accuracy_value)
        status_form.addRow("评测证据", self.accuracy_note)
        status_form.addRow("LLM 状态", self.llm_status)
        self._update_llm_status(False)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.log = QTextBrowser()
        self.log.setOpenExternalLinks(False)
        actions = FlowLayout()
        self.report_button = QPushButton("打开审计报告")
        self.report_button.setEnabled(False)
        self.report_button.clicked.connect(self._open_report)
        self.review_button = QPushButton("查看转换复核层")
        self.review_button.setEnabled(False)
        self.review_button.clicked.connect(self._open_review)
        self.locate_button = QPushButton("定位结果")
        self.locate_button.setEnabled(False)
        self.locate_button.clicked.connect(self._locate_result)
        self.cancel_button = QPushButton("取消")
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self._cancel)
        self.run_button = QPushButton("开始转换")
        self.run_button.setProperty('role', 'primary')
        self.run_button.setEnabled(False)
        self.run_button.setDefault(True)
        self.run_button.clicked.connect(self._run)
        actions.addWidget(self.report_button)
        self.gt_button = QPushButton("质量复核 / GT")
        self.gt_button.setEnabled(False)
        self.gt_button.clicked.connect(self._open_gt)
        actions.addWidget(self.gt_button)
        actions.addWidget(self.review_button)
        actions.addWidget(self.locate_button)
        actions.addWidget(self.cancel_button)
        actions.addWidget(self.run_button)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        heading_row = QHBoxLayout()
        heading_row.addWidget(header, 1)
        self.api_entry_button = QPushButton('转换 API 设置')
        self.api_entry_button.setToolTip('填写本次转换的 API URL、会话密钥和模型，读取模型或执行真实调用测试。')
        self.api_entry_button.clicked.connect(self._show_api_settings)
        heading_row.addWidget(self.api_entry_button)
        layout.addLayout(heading_row)
        layout.addSpacing(6)
        settings_scroll = QScrollArea()
        settings_scroll.setObjectName('FiberWeaveIntakeSettings')
        settings_scroll.setWidgetResizable(True)
        settings_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        settings_content = QWidget()
        settings_layout = QVBoxLayout(settings_content)
        for panel in (source_box, output_box, status_box):
            settings_layout.addWidget(panel)
        settings_scroll.setWidget(settings_content)
        # Wrapping is the layout policy, not merely hiding an overflowing bar.
        for form in (source_form, output_form, api_form, status_form):
            form.setRowWrapPolicy(QFormLayout.WrapLongRows)
            form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        for label in settings_content.findChildren(QLabel):
            label.setWordWrap(True)
            label.setMinimumWidth(0)
            label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        for combo in settings_content.findChildren(QComboBox):
            combo.setMinimumContentsLength(14)
            combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        settings_content.setMinimumWidth(0)
        self.log.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.settings_scroll = settings_scroll
        layout.addWidget(settings_scroll, 3)
        layout.addWidget(self.progress)
        layout.addWidget(self.log, 1)
        layout.addLayout(actions)

    def _show_api_settings(self):
        self.provider_combo.setCurrentIndex(self.provider_combo.findData('api'))
        self.api_box.show()
        self.settings_scroll.ensureWidgetVisible(self.api_box)
        self.api_url.setFocus()

    def _restore_settings(self) -> None:
        self.python_edit.setText(
            self.settings.value(
                f"{self.SETTINGS_PREFIX}/python", default_worker_python()
            )
        )
        engine_key = f"{self.SETTINGS_PREFIX}/engine"
        saved_engine = self.settings.value(engine_key, "", type=str)
        try:
            engine = str(restore_engine_root(saved_engine))
            self.engine_edit.setText(engine)
            if saved_engine != engine:
                self.settings.setValue(engine_key, engine)
                self.settings.sync()
                if saved_engine:
                    self.log.append("已恢复可用的共享引擎路径；历史设置指向的目录已失效。")
        except EngineNotFoundError as ex:
            self.engine_edit.setText(str(saved_engine or ""))
            self.log.append(escape(str(ex)))
        self.output_edit.setText(
            self.settings.value(f"{self.SETTINGS_PREFIX}/output", "")
        )

    def _load_demo(self) -> None:
        try:
            engine = resolve_engine_root(self.engine_edit.text().strip() or None)
            demo_dir = Path(self.settings.value(
                f"{self.SETTINGS_PREFIX}/demo_dir",
                str(Path.home() / "FiberWeave-Demo"),
            ))
            demo_path = ensure_demo_dxf(demo_dir)
            output_dir = demo_dir / "delivery"
            self.input_edit.setText(str(demo_path))
            self.output_edit.setText(str(output_dir))
            self.engine_edit.setText(str(engine))
            self.source_epsg.clear()
            self.target_epsg.clear()
            self.profile_edit.clear()
            self.llm_check.setChecked(False)
            self.settings.setValue(f"{self.SETTINGS_PREFIX}/demo_dir", str(demo_dir))
            self.log.setText(
                "<b>离线演示数据已就绪。</b> 这是无真实项目标识、无 CRS 声明的合成图；"
                "运行后将真实调用本地语义流水线。"
            )
            self._inspect_input()
        except Exception as ex:
            QMessageBox.warning(self, "离线演示不可用", str(ex))

    def _update_llm_status(self, enabled: bool) -> None:
        if enabled:
            self.llm_status.setText(
                "<span style='color:#176a64'>开启 · 使用所选模型来源 · 实际调用结果见转换日志</span>"
            )
        else:
            self.llm_status.setText(
                "<span style='color:#52666e'>关闭 · 纯规则 · 断网可运行</span>"
            )

    def _update_quality(self, payload: dict | None = None) -> None:
        snapshot = build_quality_snapshot(payload)
        self.health_value.setText(snapshot.structural_health)
        self.mapping_value.setText(snapshot.automatic_mapping)
        self.accuracy_value.setText(snapshot.verified_accuracy)
        self.accuracy_note.setText(snapshot.accuracy_note)

    def _browse_input(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "选择通信 CAD 图纸", "", "CAD 图纸 (*.dwg *.dxf)"
        )
        if path:
            self.input_edit.setText(path)
            self._inspect_input()
            if not self.output_edit.text().strip():
                self.output_edit.setText(str(Path(path).parent / f"{Path(path).stem}_FiberWeave"))

    def _browse_profile(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "选择图纸级语义 profile", "", "YAML (*.yaml *.yml)"
        )
        if path:
            self.profile_edit.setText(path)

    def _browse_output(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "选择交付目录")
        if path:
            self.output_edit.setText(path)

    def _browse_python(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "选择 Worker Python", "", "Python (python.exe python)"
        )
        if path:
            self.python_edit.setText(path)

    def _browse_engine(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "选择 CAD2GIS 引擎根目录")
        if path:
            self.engine_edit.setText(path)

    @staticmethod
    def _optional_int(text: str, label: str):
        value = text.strip()
        if not value:
            return None
        try:
            return int(value)
        except ValueError as ex:
            raise ValueError(f"{label}必须是整数 EPSG 编码") from ex

    def _request(self) -> PluginConversionRequest:
        input_path = self.input_edit.text().strip()
        output_dir = self.output_edit.text().strip()
        if not Path(input_path).is_file():
            raise ValueError("请选择存在的 DWG/DXF 文件")
        if not output_dir:
            raise ValueError("请选择输出目录")
        return PluginConversionRequest(
            input_path=input_path,
            output_dir=str(Path(output_dir) / (datetime.now().strftime("run_%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:6])),
            output_format=str(self.format_combo.currentData()),
            python_executable=self.python_edit.text().strip(),
            engine_root=self.engine_edit.text().strip() or None,
            semantic_profile=self.profile_edit.text().strip() or None,
            source_epsg=self._optional_int(self.source_epsg.text(), "源 EPSG"),
            target_epsg=self._optional_int(self.target_epsg.text(), "目标 EPSG"),
            enable_llm=self.llm_check.isChecked(),
            llm_model=self.api_model.currentText().strip() if self.provider_combo.currentData() == "api" else str(self.model_combo.currentData() or "qwen3:1.7b"),
            llm_provider=self.provider_combo.currentData(),
            llm_base_url=self.api_url.text().strip(),
            llm_api_key=self.api_key.text().strip() or None,
        )

    def _run(self) -> None:
        if self._inspected_path != self.input_edit.text().strip():
            self._inspect_input()
            return
        if self.task is not None:
            return
        try:
            request = self._request()
            resolve_engine_root(request.engine_root)
        except Exception as ex:
            QMessageBox.warning(self, "参数不完整", str(ex))
            return
        self.settings.setValue(f"{self.SETTINGS_PREFIX}/python", request.python_executable)
        self.settings.setValue(f"{self.SETTINGS_PREFIX}/engine", request.engine_root or "")
        self.settings.setValue(f"{self.SETTINGS_PREFIX}/output", self.output_edit.text().strip())
        self.last_result = None
        self.last_presentation = None
        self.report_button.setEnabled(False)
        self.review_button.setEnabled(False)
        self.locate_button.setEnabled(False)
        self.progress.setValue(0)
        self._update_quality()
        self.log.clear()
        self.log.append("<b>已提交后台任务。</b> 语义规则仍由共享 CAD2GIS 核心执行。")
        self.task = ConversionTask(request)
        self.task.message.connect(self._message)
        self.task.progressChanged.connect(lambda value: self.progress.setValue(int(value)))
        self.task.result_ready.connect(self._completed)
        self.task.failed.connect(self._failed)
        self.run_button.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self.conversionStateChanged.emit(True)
        QgsApplication.taskManager().addTask(self.task)

    def _message(self, message: str) -> None:
        if message:
            self.log.append(message.replace("\n", "<br>"))

    def _completed(self, payload: dict) -> None:
        self.task = None
        self.last_result = payload
        self.gt_button.setEnabled(bool(payload.get("stats", {}).get("review_workbench")))
        llm = payload.get("stats", {}).get("llm_context", {})
        if llm.get("enabled"):
            self.llm_status.setText(f"{llm.get('model')} · {llm.get('status')} · 核验接受 {llm.get('verified_objects', 0)} · 待审建议 {llm.get('suggestion_groups', 0)} 组 · 请求 {llm.get('api_requests', 0)} 次 / 成功 {llm.get('successful_requests', 0)} 次 · 跳过已完成派生 {llm.get('skipped_resolved_objects', 0)} · 缓存 {llm.get('cache_hits', 0)} · 失败 {llm.get('failures', 0)}")
        elif llm.get("status") == "rules_fallback":
            self.llm_status.setText(f"{llm.get('model')} 不可用；本次已自动按既有规则完成转换")
        self.run_button.setEnabled(self._inspected_path == self.input_edit.text().strip())
        self.cancel_button.setEnabled(False)
        self.progress.setValue(100)
        self._update_quality(payload)
        self.review_button.setEnabled(bool(payload.get("total_review_features")))
        self.log.append("<b style='color:#2E7D32'>转换完成。</b>")
        self.log.append(escape(profile_summary(payload)))
        identity = payload.get("stats", {}).get("engine", {})
        if identity.get("sha256"):
            self.log.append(f"共享核心指纹：{identity['sha256'][:16]}")
        if payload.get("report_html"):
            self.report_button.setEnabled(True)
        if self.format_combo.currentData() != "geojson":
            try:
                loaded = load_delivery(
                    payload,
                    self.iface,
                    self.engine_edit.text().strip() or None,
                    basemap_mode=str(self.basemap_combo.currentData()),
                    open_project=self.load_check.isChecked(),
                )
                self.last_presentation = loaded
                self.log.append(
                    f"标准 QGIS 工程已生成: {loaded['qgz']}"
                )
                self.log.append(
                    f"工程 CRS {loaded['project_crs'] or '未知'} · "
                    f"八层 {len(loaded['loaded_layers'])}/8 · "
                    f"底图 {len(loaded['basemaps'])}/2。"
                )
                if loaded["opened"]:
                    self.locate_button.setEnabled(True)
                for warning in loaded["warnings"]:
                    self.log.append(f"<span style='color:#A15C00'>{warning}</span>")
            except Exception as ex:
                self.log.append(f"<span style='color:#B71C1C'>结果加载失败: {ex}</span>")
        self.conversionStateChanged.emit(False)

    def _failed(self, message: str) -> None:
        self.task = None
        self.run_button.setEnabled(self._inspected_path == self.input_edit.text().strip())
        self.cancel_button.setEnabled(False)
        self.conversionStateChanged.emit(False)
        self.log.append(f"<b style='color:#B71C1C'>{message}</b>")

    def _cancel(self) -> None:
        if self.task is not None:
            self.task.cancel()
            self.log.append("正在取消 worker …")

    def _open_report(self) -> None:
        if not self.last_result:
            return
        report = self.last_result.get("report_html")
        if report and Path(report).is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.abspath(report)))

    def _open_review(self) -> None:
        if not self.last_result:
            return
        try:
            layers = load_conversion_review(self.last_result, self.iface)
            self.log.append(f"已加载 {len(layers)} 个只读复核层；它们不属于正式八业务层。")
        except Exception as ex:
            self.log.append(f"复核层加载失败: {ex}")

    def _locate_result(self) -> None:
        if locate_delivery(self.iface):
            self.log.append("已按标准工程范围定位到业务网络。")
        else:
            self.log.append("<span style='color:#A15C00'>当前工程没有可用业务范围。</span>")

    def _open_gt(self):
        if self.last_result:
            path = self.last_result.get("stats", {}).get("review_workbench")
            if path:
                QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def _probe(self, args, callback, payload=None):
        if self._closing:
            return None
        try:
            engine = resolve_engine_root(self.engine_edit.text().strip() or None)
        except EngineNotFoundError as ex:
            error = {"error": str(ex)}
            QTimer.singleShot(0, lambda: callback(error) if not self._closing else None)
            return None
        proc = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        env.insert("PYTHONPATH", os.pathsep.join([str(engine / "vendor"), str(engine)]))
        env.insert("PYTHONIOENCODING", "utf-8")
        proc.setProcessEnvironment(env)
        proc.setWorkingDirectory(str(engine))
        completed = False

        def deliver(result):
            nonlocal completed
            if completed:
                return
            completed = True
            if not self._closing:
                callback(result)
            proc.deleteLater()

        def finished(*_):
            if completed or self._closing:
                deliver({})
                return
            try:
                raw = bytes(proc.readAllStandardOutput()).decode("utf-8")
                result = json.loads(raw.strip().splitlines()[-1])
                if not isinstance(result, dict):
                    raise ValueError("检测进程未返回有效结果")
            except Exception as ex:
                result = {"error": str(ex)}
            deliver(result)

        def process_error(error):
            if error == QProcess.FailedToStart:
                deliver({"error": "无法启动 Worker Python，请检查解释器路径：" + proc.errorString()})

        proc.finished.connect(finished)
        proc.errorOccurred.connect(process_error)
        if payload is not None:
            def write_payload():
                proc.write(json.dumps(payload).encode("utf-8"))
                proc.closeWriteChannel()
            proc.started.connect(write_payload)
        proc.start(self.python_edit.text().strip(), ["-m", "services.intake_cli", *args])
        return proc

    def closeEvent(self, event):
        # A late probe completion must not access widgets while Qt destroys
        # the dialog. Disconnect before terminating child processes.
        self._closing = True
        for proc in self.findChildren(QProcess):
            for signal in (proc.finished, proc.errorOccurred):
                try:
                    signal.disconnect()
                except TypeError:
                    pass
            if proc.state() != QProcess.NotRunning:
                proc.kill()
                proc.waitForFinished(1000)
        super().closeEvent(event)

    def showEvent(self, event):
        self._closing = False
        super().showEvent(event)

    def _api_probe(self, action):
        self.api_list_button.setEnabled(False)
        self.api_test_button.setEnabled(False)
        self.api_status.setText("正在向所选服务发送真实请求…")
        def completed(result):
            self.api_list_button.setEnabled(True)
            self.api_test_button.setEnabled(True)
            if result.get("error"):
                self.api_status.setText(result["error"])
            elif action == "list":
                current = self.api_model.currentText()
                self.api_model.clear()
                self.api_model.addItems(result.get("models", []))
                if current:
                    self.api_model.setEditText(current)
                self.api_status.setText(f"读取 {self.api_model.count()} 个模型，请选择并测试。")
            else:
                self.api_status.setText(f"真实调用通过 · {result.get('model')} · {result.get('wall_seconds')} 秒 · FAT → BOITE")
        self._api_request = self._probe(["--api-action", action], completed, {
            "base_url": self.api_url.text().strip(), "api_key": self.api_key.text().strip() or None,
            "model": self.api_model.currentText().strip(),
        })

    def _invalidate_inspection(self):
        self._inspection_token += 1
        self._inspected_path = None
        self._last_input = ''
        if hasattr(self, 'run_button'):
            self.run_button.setEnabled(False)
            self.run_button.setText('识别完成后开始转换')

    def _inspect_input(self):
        path = self.input_edit.text().strip()
        if path == self._last_input or not Path(path).is_file():
            return
        self._last_input = path
        self._inspection_token += 1
        token = self._inspection_token
        self.run_button.setEnabled(False)
        self.run_button.setText('正在识别图纸')
        self.source_epsg.clear()
        self.target_epsg.clear()
        self.crs_note.setText("正在读取图纸坐标声明…")
        def apply(result):
            if self.input_edit.text().strip() != path or token != self._inspection_token:
                return
            succeeded = not result.get('error') and bool(result.get('source_sha256'))
            self._inspected_path = path if succeeded else None
            self.run_button.setEnabled(succeeded and self.task is None)
            self.run_button.setText('开始转换' if succeeded else '请重新选择图纸以重试')
            if not succeeded:
                self._last_input = ''
            if result.get("source_epsg") and not self.source_epsg.text().strip():
                self.source_epsg.setText(str(result["source_epsg"]))
            note = result.get("error") or result.get("note", "坐标系未知")
            location = result.get('location_evidence') or {}
            if location:
                note += '\n地区线索：' + location['region']['label'] + '\n方位证据：' + location['orientation']['label']
            match = result.get("reviewed_drawing")
            if match:
                note += f"；已匹配审核规则：{match['name']}"
            audit = result.get('source_audit') or {}
            if audit:
                note += '\n' + audit['summary_text']
                note += '\n' + '\n'.join(w['message'] + ' ' + w['required_action'] for w in audit['warnings'])
            self.crs_note.setText(note)
        self._inspection = self._probe(["--input", path], apply)

    def _refresh_models(self):
        def apply(result):
            if result.get("error") and "models" not in result:
                self.llm_status.setText("模型检测失败：" + str(result["error"]))
                return
            self._model_installations = {m["id"]: m.get("installation", {}) for m in result.get("models", [])}
            current = self.model_combo.currentData()
            self.model_combo.clear()
            for model in result.get("models", []):
                suffix = "已安装" if model["installed"] else "未安装"
                self.model_combo.addItem(model["label"] + " · " + suffix, model["id"])
            index = self.model_combo.findData(current)
            if index >= 0:
                self.model_combo.setCurrentIndex(index)
            self._update_llm_status(self.llm_check.isChecked())
            if not result.get("available"):
                self.llm_status.setText("本地 Ollama 未启动；纯规则转换可用")
        self._model_probe = self._probe(["--models"], apply)

    def _show_model_installation(self):
        model = str(self.model_combo.currentData() or "qwen3:1.7b")
        setup = getattr(self, "_model_installations", {}).get(model, {}).get("platforms", {})
        box = QDialog(self)
        box.setWindowTitle("本地模型安装")
        box.resize(740, 620)
        layout = QVBoxLayout(box)
        note = QLabel("模型不可用时，转换会自动按既有规则继续。首次安装需要网络。\n请选择终端环境，逐步执行；完成后关闭此窗口并点击“检测本地模型”。")
        note.setWordWrap(True)
        layout.addWidget(note)
        platform = QComboBox()
        platform.addItem("Windows · PowerShell", "windows")
        platform.addItem("Linux · Bash / sh", "linux")
        platform.setCurrentIndex(0 if sys.platform == "win32" else 1)
        layout.addWidget(platform)
        steps = QComboBox()
        layout.addWidget(steps)
        instruction = QLabel()
        instruction.setWordWrap(True)
        layout.addWidget(instruction)
        code = QPlainTextEdit()
        code.setReadOnly(True)
        layout.addWidget(code, 1)
        buttons = QHBoxLayout()
        download, copy, close = QPushButton("打开官方下载"), QPushButton("复制当前步骤命令"), QPushButton("关闭")
        for button in (download, copy, close):
            buttons.addWidget(button)
        layout.addLayout(buttons)
        def select_step():
            step = steps.currentData() or {}
            instruction.setText(step.get("label", "请先关闭窗口并点击“检测本地模型”加载安装步骤，或打开官方下载页。"))
            code.setPlainText(step.get("command", ""))
            copy.setEnabled(bool(step.get("command")))
            copy.setText("复制当前步骤命令")
        def select_platform():
            steps.clear()
            for index, step in enumerate(setup.get(platform.currentData(), {}).get("steps", []), 1):
                steps.addItem(f"步骤 {index}", step)
            select_step()
        platform.currentIndexChanged.connect(select_platform)
        steps.currentIndexChanged.connect(select_step)
        download.clicked.connect(lambda: QDesktopServices.openUrl(QUrl("https://ollama.com/download")))
        def copy_step():
            QApplication.clipboard().setText(code.toPlainText())
            copy.setText("已复制")
        copy.clicked.connect(copy_step)
        close.clicked.connect(box.accept)
        select_platform()
        box.exec_()
