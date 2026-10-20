"""Q1: read-only G0 selection and issue navigation in native QGIS."""
from qgis.PyQt.QtCore import Qt, QThread, QTimer, pyqtSignal
from qgis.PyQt.QtWidgets import (
    QAction, QAbstractItemView, QComboBox, QDockWidget, QHBoxLayout, QLabel, QListWidget,
    QListWidgetItem, QPlainTextEdit, QPushButton, QSplitter, QTabWidget,
    QToolButton, QVBoxLayout, QWidget,
)
from qgis.core import QgsProject
from qgis.gui import QgsMapToolPan

from cad2gis.commands import MockProvider
from ..map_tools.inspect import InspectMapTool
from .layers import NAMES, OwnedLayers
from .session import ReadOnlySession


FIXTURES = {'normal': '正常场景', 'topology_gap': '拓扑缺口', 'crs_blocked': 'CRS 未确认'}
STATES = {'FACT': '事实记录', 'DERIVED': '推导', 'CANDIDATE': '候选', 'UNKNOWN': '未知', 'APPROVED_DRAFT': '已批准草案'}
MESSAGES = {'issue.unconnected_premise': '用户建筑尚未连接到网络',
            'issue.crs_unknown': '坐标参考系尚未确认'}


class ReadOnlyWorkbenchDock(QDockWidget):
    """Agent adapters call agent_snapshot / locate_from_snapshot on the UI thread.

    selectionContextChanged emits detached JSON, never QgsFeature/QgsVectorLayer.
    No Agent runtime or plugin entry changes are required to use this component.
    """
    selectionContextChanged = pyqtSignal(dict)

    def __init__(self, iface):
        super().__init__('FiberWeave · 地图检查 Q1', iface.mainWindow())
        self.setObjectName('FiberWeaveQ1Workbench')
        self.iface = iface
        self.canvas = iface.mapCanvas()
        self.session = ReadOnlySession(MockProvider('normal'))
        self.layers = OwnedLayers(self.canvas, self._map_selected)
        self._previous_tool = None
        self._restoring = False
        self._signals_bound = False
        self._fixture = None
        self.inspect_tool = InspectMapTool(self.canvas, self._map_hit,
            self.clear_selection, self._tool_deactivated)
        self.setMinimumWidth(430)
        body = QWidget()
        layout = QVBoxLayout(body)
        self.banner = QLabel('请选择合成场景。')
        self.banner.setWordWrap(True)
        self.banner.setStyleSheet('QLabel {background:#e9f2f5; color:#234b61; padding:10px; border-radius:4px;}')
        layout.addWidget(self.banner)
        row = QHBoxLayout()
        row.addWidget(QLabel('演示场景'))
        self.fixture_combo = QComboBox()
        for key, name in FIXTURES.items():
            self.fixture_combo.addItem(name, key)
        self.fixture_combo.activated.connect(lambda index: self.load_fixture(self.fixture_combo.itemData(index)))
        row.addWidget(self.fixture_combo, 1)
        layout.addLayout(row)
        row = QHBoxLayout()
        self.inspect_action = QAction('地图选择 / 框选', self)
        self.inspect_action.setCheckable(True)
        self.inspect_action.triggered.connect(self.activate_inspect)
        self.inspect_action.setEnabled(False)
        self.inspect_tool.setAction(self.inspect_action)
        inspect_button = QToolButton()
        inspect_button.setDefaultAction(self.inspect_action)
        row.addWidget(inspect_button)
        self.clear_button = QPushButton('清除选择 · Esc')
        self.clear_button.clicked.connect(self.clear_selection)
        row.addWidget(self.clear_button)
        self.extent_button = QPushButton('查看全景')
        self.extent_button.clicked.connect(lambda: self.layers.zoom([o['fw_uuid'] for o in self.session.objects]))
        row.addWidget(self.extent_button)
        layout.addLayout(row)
        self.tabs = QTabWidget()
        self.object_list = QListWidget()
        self.object_list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.object_list.itemSelectionChanged.connect(self._object_activated)
        self.object_details = self._text()
        self.object_page = QSplitter(Qt.Vertical)
        self.object_page.addWidget(self.object_list)
        self.object_page.addWidget(self.object_details)
        self.object_page.setSizes([220, 340])
        self.tabs.addTab(self.object_page, '对象')
        self.tabs.addTab(self._text('Q1 先提供稳定对象选择。关系详情等待领域只读 Provider 接入。'), '关系')
        self.issue_page = QSplitter(Qt.Vertical)
        self.issue_list = QListWidget()
        self.issue_list.itemClicked.connect(self._issue_activated)
        self.issue_details = self._text('点击问题，将定位其引用对象。')
        self.issue_page.addWidget(self.issue_list)
        self.issue_page.addWidget(self.issue_details)
        self.issue_page.setSizes([200, 320])
        self.tabs.addTab(self.issue_page, '问题')
        self.tabs.addTab(self._text('候选记录保持只读。方案预览与审核将在后续阶段接入。'), '候选')
        self.delivery_text = self._text('NOT_PUBLISHED · 不生成工程交付。')
        self.tabs.addTab(self.delivery_text, '交付')
        layout.addWidget(self.tabs, 1)
        self.status = QLabel('点选或拖框选择；点击问题定位；Esc 退出选择工具。')
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.setWidget(body)
        self._render_selection()

    @staticmethod
    def _text(value=''):
        widget = QPlainTextEdit()
        widget.setReadOnly(True)
        widget.setPlainText(value)
        return widget

    def _bind(self):
        if not self._signals_bound:
            QgsProject.instance().cleared.connect(self._project_cleared)
            QgsProject.instance().layersWillBeRemoved.connect(self._layers_removing)
            self._signals_bound = True

    def showEvent(self, event):
        self._bind()
        super().showEvent(event)

    def _layers_removing(self, layer_ids):
        if set(layer_ids).intersection(self.layers.layer_ids):
            # Do not modify the registry recursively during layer deletion.
            view_id = self.session.view_id
            QTimer.singleShot(0, lambda: self._external_layers_removed(view_id))

    def _external_layers_removed(self, view_id):
        if view_id == self.session.view_id:
            self._project_cleared()

    def load_fixture(self, name):
        if name not in FIXTURES:
            raise ValueError('未知合成场景。')
        self._reset()
        self._fixture = name
        self.session = ReadOnlySession(MockProvider(name, allowed_channel='QGIS'))
        try:
            self.session.refresh()
            crs = self.session.context_record()['project_crs']
            self.layers.load(self.session.objects, crs)
            self.inspect_action.setEnabled(bool(crs))
            self.extent_button.setEnabled(bool(crs))
            self.fixture_combo.setCurrentIndex(self.fixture_combo.findData(name))
            self.object_list.blockSignals(True)
            for record in self.session.objects:
                item = QListWidgetItem(f"{record.get('code') or '无编码'}  ·  {NAMES.get(record['object_type'], record['object_type'])}  ·  {STATES.get(record['state'], record['state'])}")
                item.setData(Qt.UserRole, record['fw_uuid'])
                self.object_list.addItem(item)
            self.object_list.blockSignals(False)
            for issue in self.session.issues:
                item = QListWidgetItem(f"{issue['severity']} · {MESSAGES.get(issue['message_key'], issue['message_key'])}")
                item.setData(Qt.UserRole, issue['fw_uuid'])
                self.issue_list.addItem(item)
            self.tabs.setTabText(2, f'问题 ({len(self.session.issues)})')
            ready = self.session.readiness
            self.banner.setText(f"SYNTHETIC_TEST · MOCK · NOT_PUBLISHED\n{FIXTURES[name]} | revision {ready['revision']} | CRS {crs or '未确认'}\n只读场景：{len(self.session.objects)} 个对象 · {len(self.session.issues)} 个问题")
            self.delivery_text.setPlainText(f"发布状态：NOT_PUBLISHED\n冻结：{'是' if ready['frozen'] else '否'}\n规则：{self.session.context.versions.ruleset}\n场景指纹：{self.session.context.scene_fingerprint}\n\nQ1 不执行审核、持久化写入或发布。")
            self.status.setText('CRS 未确认：仅属性检查，地图选择和定位已禁用。' if not crs else '已加载。点击“地图选择 / 框选”开始，或打开“问题”页定位。')
            self._render_selection()
            self._emit_context()
        except Exception as error:
            self._reset()
            self.status.setText(f'加载失败：{error}')
            raise

    def _reset(self):
        self.clear_selection()
        self.layers.clear()
        self.session.invalidate()
        self.object_list.clear()
        self.issue_list.clear()
        self.inspect_action.setEnabled(False)
        self.extent_button.setEnabled(False)

    def _project_cleared(self):
        self._reset()
        self.banner.setText('工程上下文已失效 · 请重新加载场景。')
        self.status.setText('工程或显示图层已移除，旧选择与 Agent 定位请求已失效。')
        self.selectionContextChanged.emit({})

    def activate_inspect(self, checked=True):
        if not self.inspect_action.isEnabled():
            return
        if not checked:
            self.clear_selection()
            return
        if self.canvas.mapTool() is not self.inspect_tool:
            self._previous_tool = self.canvas.mapTool()
            self.canvas.setMapTool(self.inspect_tool)
        self.inspect_action.setChecked(True)
        self.clear_button.setEnabled(True)
        self.status.setText('点选优先识别点对象；拖框多选。重叠同类对象全部列出，可在列表检查。Esc 取消。')

    def _restore_tool(self):
        if self.canvas.mapTool() is self.inspect_tool:
            from qgis.PyQt import sip
            previous = self._previous_tool
            if previous is None or sip.isdeleted(previous):
                previous = QgsMapToolPan(self.canvas)
                self._previous_tool = previous
            self._restoring = True
            try:
                self.canvas.setMapTool(previous)
            finally:
                self._restoring = False

    def _tool_deactivated(self):
        if not self._restoring:
            self.clear_selection(restore_tool=False)

    def _map_hit(self, start, end, rectangle):
        try:
            self._select(self.layers.hit_test(start, end, rectangle))
            self.tabs.setCurrentWidget(self.object_page)
        except Exception as error:
            self._failed(error)

    def _map_selected(self, uuids):
        try:
            self._select(uuids)
        except Exception as error:
            self._failed(error)

    def _object_activated(self):
        if self.session.context is None:
            return
        try:
            uuids = [item.data(Qt.UserRole) for item in self.object_list.selectedItems()]
            self._select(uuids)
            self.layers.zoom(uuids)
        except Exception as error:
            self._failed(error)

    def _issue_activated(self, item):
        issue = next(value for value in self.session.issues if value['fw_uuid'] == item.data(Qt.UserRole))
        self.issue_details.setPlainText(f"{MESSAGES.get(issue['message_key'], issue['message_key'])}\n规则：{issue['rule_id']}\n严重度：{issue['severity']}\n阻断发布：{'是' if issue['blocks_publication'] else '否'}\n对象引用：\n" + '\n'.join(issue['object_uuids']) + '\n\n问题来自 G0 合成夹具；此处不自动补建连接。')
        try:
            self._select(issue['object_uuids'])
            if not self.session.context.project_crs:
                self.status.setText('已显示问题属性；CRS 未确认，不能地图定位。')
            elif not issue['object_uuids']:
                self.status.setText('该问题没有可定位的工程对象引用。')
            else:
                self.layers.zoom(issue['object_uuids'])
                self.status.setText('已定位问题引用对象；源几何保持不变。')
        except Exception as error:
            self._failed(error)

    def _select(self, uuids):
        self.session.select(uuids)
        self.layers.select([value['fw_uuid'] for value in self.session.selected])
        self._render_selection()
        self._emit_context()

    def _render_selection(self):
        selected = self.session.selected
        self.clear_button.setEnabled(bool(selected) or self.canvas.mapTool() is self.inspect_tool)
        self.object_list.blockSignals(True)
        ids = {value['fw_uuid'] for value in selected}
        self.object_list.setCurrentRow(-1)
        for row in range(self.object_list.count()):
            item = self.object_list.item(row)
            item.setSelected(item.data(Qt.UserRole) in ids)
        self.object_list.blockSignals(False)
        if not selected:
            self.object_details.setPlainText('未选择对象。\n在地图点选 / 框选，或点击上方对象列表。')
            return
        blocks = []
        for record in selected:
            source = record.get('source_identity') or {}
            fields = '\n'.join(f"  {key}: {'未知' if value is None else value}" for key, value in record['properties'].items())
            blocks.append(f"{record.get('code') or '无编码'} · {NAMES.get(record['object_type'], record['object_type'])}\n类型：{record['object_type']}\n状态：{STATES.get(record['state'], record['state'])}\nUUID：{record['fw_uuid']}\n来源：{source.get('provider', '未知')} / {source.get('native_id', '未知')}\n规范属性：\n{fields or '  暂无'}\n证据引用：{len(record['evidence_uuids'])} 条" + ('\n' + '\n'.join(record['evidence_uuids']) if record['evidence_uuids'] else '（暂无记录）'))
        self.object_details.setPlainText(f'已选择 {len(selected)} 个对象\n\n' + '\n\n'.join(blocks))
        self.status.setText(f'已选择 {len(selected)} 个对象 · 按 UUID 检查 · 未修改源数据')

    def clear_selection(self, *_args, restore_tool=True):
        self.session.clear()
        self.layers.select([])
        self.inspect_tool.clean()
        if restore_tool:
            self._restore_tool()
        self.issue_list.clearSelection()
        self.issue_details.setPlainText('点击问题，将定位其引用对象。')
        self._render_selection()
        self.status.setText('已清除选择和高亮。')
        self._emit_context()

    def _emit_context(self):
        if self.session.context is not None:
            self.selectionContextChanged.emit(self.session.snapshot())

    def _failed(self, error):
        if self.session.context is None:
            self._project_cleared()
        self.status.setText(str(error))

    def agent_snapshot(self):
        if QThread.currentThread() != self.thread():
            raise RuntimeError('QGIS 上下文只能在主线程采集。')
        return self.session.snapshot()

    def locate_from_snapshot(self, snapshot, object_uuids):
        if QThread.currentThread() != self.thread():
            return False
        if self.session.context is not None and not self.session.context.project_crs:
            self.status.setText('CRS 未确认，已拒绝 Agent 地图定位；仍可检查属性。')
            return False
        if not self.session.locate(snapshot, object_uuids):
            self.status.setText('已忽略失效、重复或不匹配的定位结果。')
            return False
        self.layers.select([record['fw_uuid'] for record in self.session.selected])
        self._render_selection()
        self.layers.zoom(object_uuids)
        self._emit_context()
        return True

    def closeEvent(self, event):
        self._reset()
        if self._signals_bound:
            project = QgsProject.instance()
            project.cleared.disconnect(self._project_cleared)
            project.layersWillBeRemoved.disconnect(self._layers_removing)
            self._signals_bound = False
        self.selectionContextChanged.emit({})
        super().closeEvent(event)
