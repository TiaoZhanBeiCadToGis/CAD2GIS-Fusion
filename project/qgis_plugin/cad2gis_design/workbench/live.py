"""Installed-plugin workbench for the currently opened conversion delivery."""
from uuid import uuid4

from qgis.PyQt import sip
from qgis.PyQt.QtCore import Qt, QThread, QTimer, pyqtSignal
from qgis.PyQt.QtWidgets import (QAction, QAbstractItemView, QDockWidget, QLabel,
    QListWidget, QListWidgetItem, QPlainTextEdit, QSplitter, QTabWidget,
    QToolBar, QVBoxLayout, QWidget, QMenu, QToolButton)
from qgis.core import QgsApplication, QgsProject, QgsVectorLayer
from qgis.gui import QgsMapToolPan

from ..map_tools.inspect import InspectMapTool
from .delivery import DeliveryLayers, read_delivery
from .layers import NAMES
from .editing import read_working_delivery, working_layers, normalize_work_tree
from .editor import GeometryEditor
from .planning import NetworkPlanner
from .operations import NetworkOperations
from .publication import DesignPublication
from .agent_chat import AgentChat
from .topology_panel import TopologyPanel
from .cold_design import ColdDesignPanel
from .imagery import ImageryPanel
from .multisource import MultisourceRoutingPanel
from .theme import apply_theme, install_dock_title, set_role
from .adaptive_layout import AdaptiveTabs,install_topology_popout


class DeliveryWorkbench(QDockWidget):
    selectionContextChanged = pyqtSignal(dict)

    def __init__(self, iface, convert_callback, basemap_callback=None, premise_design_callback=None, *, ftth_callback=None):
        super().__init__('FiberWeave — 可读，可审，可设计', iface.mainWindow())
        self.setObjectName('FiberWeaveDeliveryWorkbench')
        apply_theme(self)
        self.title_label = install_dock_title(self)
        self.setMinimumSize(360,240)
        self.iface, self.canvas = iface, iface.mapCanvas()
        self.premise_design_callback = premise_design_callback
        self.project = QgsProject.instance()
        self.ready, self.busy = False, False
        self.delivery, self.records, self.selected = None, {}, []
        self.view_id, self.generation = str(uuid4()), 0
        self._previous_tool, self._restoring = None, False
        self._connections, self._layer_connections = [], []
        self.layers = DeliveryLayers(self.canvas, self._select)
        self.tool = InspectMapTool(self.canvas, self._map_hit, self.clear_selection, self._tool_deactivated)
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.timeout.connect(self.refresh)
        self.toolbar = QToolBar('FiberWeave 功能', iface.mainWindow())
        self.toolbar.setObjectName('FiberWeaveFunctionToolbar')
        self.toolbar.setToolButtonStyle(Qt.ToolButtonIconOnly)
        self.toolbar.setMovable(True)
        iface.mainWindow().addToolBarBreak(Qt.TopToolBarArea)
        iface.mainWindow().addToolBar(Qt.TopToolBarArea, self.toolbar)
        self.actions = {}
        for key, text, icon, callback in (
            ('convert', '数据接入：CAD 解析与语义映射', 'mActionAddOgrLayer.svg', convert_callback),
            ('open', '打开工程', 'mActionFileOpen.svg', lambda: iface.actionOpenProject().trigger()),
            ('visualize', '网络可视化', 'mIconTopologyChecker.svg', self.show_topology_visualization),
            ('agent', 'Agent：当前工程对话与受控地图操作', 'mActionTextAnnotation.svg', self.show_agent),
            ('select', '地图选择', 'mActionSelectRectangle.svg', self.activate),
            ('objects', '资产溯源：对象属性与来源证据', 'mActionIdentify.svg', lambda: self.show_page(0)),
            ('edit', '资产整编：设施绘制、几何调整与属性维护', 'mActionToggleEditing.svg', lambda: self.show_page(2)),
            ('topology', '网络建模：连接关系与连通性校验', 'mIconTopologicalEditing.svg', lambda: self.planner.show_mode('TOPOLOGY')),
            ('growth', '容量规划：需求预测与扩容评估', 'mActionAdd.svg', lambda: self.planner.show_mode('GROWTH')),
            ('completion', '接入设计：缺口诊断与路径迭代', 'mActionAddPolyline.svg', lambda: self.planner.show_mode('COMPLETION')),
            ('trace', '业务路径：服务关系与上下游设施', 'mActionZoomToSelected.svg', lambda: self.operations.show_mode('TRACE')),
            ('quantities', '资源核算：实物工程量与版本增量', 'mActionOpenTable.svg', lambda: self.operations.show_mode('QUANTITIES')),
            ('reliability', '韧性评估：单点失效与保护方案验证', 'mIconCertificate.svg', lambda: self.operations.show_mode('RELIABILITY')),
            ('publication', '成果编制：交付校核、审阅图幅与版本归档', 'mActionNewLayout.svg', lambda: self.show_page(5)),
            ('issues', '接入记录：查看转换时的历史问题', 'mIconWarning.svg', lambda: self.show_page(1)),
            ('clear', '清除选择', 'mActionDeselectAll.svg', self.clear_selection),
            ('extent', '查看全景', 'mActionZoomFullExtent.svg', lambda: self.layers.zoom(self.records)),
        ):
            action = QAction(QgsApplication.getThemeIcon('/'+icon), text, self)
            action.setObjectName('FiberWeave_' + key)
            action.triggered.connect(callback)
            self.actions[key] = action
            self.toolbar.addAction(action)
            if key == 'open':
                self.toolbar.addSeparator()
        self.actions['select'].setCheckable(True)
        self.tool.setAction(self.actions['select'])
        if basemap_callback:
            self.toolbar.addSeparator()
            for key, text, icon in (('street', '定位地图：恢复并显示街道底图', 'mActionZoomToLayer.svg'),
                                     ('satellite', '卫星地图：恢复并显示影像底图', 'mIconRaster.svg'),
                                     ('off', '关闭底图显示', 'mActionHideAllLayers.svg')):
                action = QAction(QgsApplication.getThemeIcon('/' + icon), text, self)
                action.setObjectName('FiberWeave_basemap_' + key)
                action.triggered.connect(lambda _checked=False, mode=key: self._basemap(basemap_callback, mode))
                self.actions[key] = action
                self.toolbar.addAction(action)
                if key == 'satellite':
                    action.setText('卫星地图')
                    action.setToolTip('卫星地图：点击显示Google，右侧箭头选择Google或Esri在线影像')
                    menu = QMenu(self.toolbar)
                    for source_mode, source_text, source_name in [('satellite', 'Google 卫星影像', 'google'), ('esri', 'Esri 卫星影像', 'esri')]:
                        source_action = menu.addAction(source_text)
                        source_action.setObjectName('FiberWeave_basemap_' + source_name)
                        source_action.triggered.connect(lambda _checked=False, mode=source_mode: self._basemap(basemap_callback, mode))
                    action.setMenu(menu)
                    button = self.toolbar.widgetForAction(action)
                    button.setPopupMode(QToolButton.MenuButtonPopup)
                    button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.summary = QLabel()
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(12)
        self.status = QLabel()
        self.status.setWordWrap(True)
        set_role(self.status, 'status')
        layout.addWidget(self.status)
        self.tabs = AdaptiveTabs(window_parent=iface.mainWindow())
        self.object_list = QListWidget()
        self.object_list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.object_list.itemSelectionChanged.connect(self._list_selected)
        self.object_details = QPlainTextEdit()
        self.object_details.setReadOnly(True)
        objects = QSplitter(Qt.Vertical)
        objects.addWidget(self.object_list)
        objects.addWidget(self.object_details)
        objects.setSizes([190, 430])
        self.tabs.addTab(objects, '对象')
        self.issue_list = QListWidget()
        self.issue_list.itemClicked.connect(self._issue_clicked)
        self.issue_details = QPlainTextEdit()
        self.issue_details.setReadOnly(True)
        issues = QSplitter(Qt.Vertical)
        issues.addWidget(self.issue_list)
        issues.addWidget(self.issue_details)
        self.tabs.addTab(issues, '审查')
        self.editor = GeometryEditor(self)
        self.tabs.addTab(self.editor, '编辑')
        self.planner = NetworkPlanner(self)
        self.tabs.addTab(self.planner, '设计')
        self.operations = NetworkOperations(self)
        self.tabs.addTab(self.operations, '校核')
        self.publication = DesignPublication(self)
        self.tabs.addTab(self.publication, '交付')
        self.agent = AgentChat(self)
        self.tabs.addTab(self.agent, 'Agent')
        self.topology = TopologyPanel(self)
        self.topology_popout = install_topology_popout(self.topology,iface.mainWindow())
        self.tabs.addTab(self.topology, '拓扑')
        self.cold = ColdDesignPanel(self)
        self.tabs.addTab(self.cold, '历史设计回查')
        self.imagery = ImageryPanel(self)
        self.tabs.addTab(self.imagery, '影像')
        self.multisource = MultisourceRoutingPanel(self)
        self.tabs.addTab(self.multisource, '多源通行设计')
        if ftth_callback is not None:
            from .ftth_entry import FtthEntry
            self.ftth_entry = FtthEntry(ftth_callback, self)
            self.tabs.addTab(self.ftth_entry, 'FTTH工程绘制')
            action = QAction(QgsApplication.getThemeIcon('/mActionAddPoint.svg'), 'FTTH工程绘制', self)
            action.setObjectName('FiberWeave_ftth')
            action.triggered.connect(lambda _checked=False: ftth_callback())
            self.actions['ftth'] = action
            self.toolbar.addAction(action)
            button = self.toolbar.widgetForAction(action)
            if button is not None:
                button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.cold.start.setEnabled(False)
        self.cold.start.setText('旧地表入口已归档，请使用多源通行设计')
        for key,text,icon,panel in [('cold','多源通行设计','mActionAddPolyline.svg',self.multisource),('imagery','影像管理','mActionAddRasterLayer.svg',self.imagery)]:
            action=QAction(QgsApplication.getThemeIcon('/'+icon),text,self)
            action.triggered.connect(lambda _checked=False,p=panel: (self.show(),self.tabs.setCurrentWidget(p)))
            self.actions[key]=action;self.toolbar.addAction(action)
            button=self.toolbar.widgetForAction(action)
            if button is not None:button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)

        self.planner.analysisReady.connect(self.topology.set_design_result)
        self.planner.analysisInvalidated.connect(self.topology.invalidate_design)
        visual_button = self.toolbar.widgetForAction(self.actions['visualize'])
        if visual_button is not None:
            visual_button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.tabs.currentChanged.connect(self._page_changed)
        from .map_guide import MapGuide
        self.map_guide = MapGuide(self)
        layout.addWidget(self.tabs)
        self.setWidget(body)
        iface.addDockWidget(Qt.RightDockWidgetArea, self)
        self.hide()
        for name in ('cleared', 'readProject', 'layersAdded', 'layersWillBeRemoved', 'crsChanged', 'fileNameChanged'):
            signal = getattr(self.project, name)
            signal.connect(self._invalidate)
            self._connections.append(signal)
        self.refresh()
        # A pre-existing QGIS profile may restore this toolbar as hidden.
        # An explicit click on the plugin entry must reveal the function row.
        self.toolbar.show()

    def toggle(self):
        visible = not self.toolbar.isVisible()
        self.toolbar.setVisible(visible)
        self.map_guide.setVisible(visible)
        if not visible:
            self.topology.suspend()
            self.clear_selection()
            self.hide()

    def _watch_layers(self):
        for layer, name in self._layer_connections:
            if not sip.isdeleted(layer):
                try:
                    getattr(layer, name).disconnect(self._invalidate)
                except (TypeError, RuntimeError):
                    pass
        self._layer_connections = []
        for layer in self.project.mapLayers().values():
            if not isinstance(layer, QgsVectorLayer):
                continue
            for name in ('dataSourceChanged', 'crsChanged', 'editingStarted', 'editingStopped',
                         'featureAdded', 'featureDeleted', 'geometryChanged', 'attributeValueChanged', 'dataChanged'):
                signal = getattr(layer, name, None)
                if signal is not None:
                    signal.connect(self._invalidate)
                    self._layer_connections.append((layer, name))

    def _invalidate(self, *_):
        if self.ready and self.delivery and self.delivery.get('working'):
            # Reject stale Agent results immediately, but preserve the native
            # edit selection while rebuilding the inspection list.
            self.view_id = str(uuid4())
            self.selectionContextChanged.emit({})
            self._refresh_timer.start(80)
            return
        self._drop(clear_native_selection=False)
        self.status.setText('工程数据已变化，正在重新检查可用功能。')
        self._set_actions()
        self._refresh_timer.start(0)

    def _drop(self, clear_native_selection=True):
        if clear_native_selection:
            self.clear_selection()
        else:
            # Invalidating a cached inspection view is not a user deselection.
            # Leave provider selection untouched, including unbound map layers.
            self.selected = []
            self.generation += 1
            self.tool.clean()
        self.layers.clear()
        self.ready, self.delivery, self.records = False, None, {}
        self.view_id = str(uuid4())
        self.object_list.blockSignals(True)
        self.object_list.clear()
        self.object_list.blockSignals(False)
        self.issue_list.clear()
        self.selectionContextChanged.emit({})

    def set_busy(self, busy):
        self.busy = bool(busy)
        self._invalidate()
        self.refresh()

    def refresh(self):
        self._refresh_timer.stop()
        self._drop(clear_native_selection=False)
        self._watch_layers()
        try:
            if self.busy:
                raise ValueError('CAD 正在转换；完成并加载结果后启用地图检查。')
            self.delivery = read_working_delivery(self.project) or read_delivery(self.project)
            self.records = self.delivery['records']
            self.layers.bind(self.delivery)
            self.ready = True
            self.object_list.blockSignals(True)
            for ref, record in self.records.items():
                item = QListWidgetItem(f"{record['code']} · {NAMES[record['role']]}")
                item.setData(Qt.UserRole, ref)
                self.object_list.addItem(item)
            self.object_list.blockSignals(False)
            for issue in self.delivery['issues']:
                target = '' if issue['object_ids'] else ' [无对应地图对象]'
                item = QListWidgetItem(f"{issue['severity']} · {issue['layer']} · {issue['message']}{target}")
                item.setData(Qt.UserRole, issue)
                self.issue_list.addItem(item)
            self.tabs.setTabText(1, f"接入记录 {len(self.delivery['issues'])}")
            source = self.delivery['manifest']['source']['name']
            if self.delivery.get('working'):
                self.status.setText(f"工程工作层：{source}\n{len(self.records)} 个对象 · 编辑后需重建拓扑和重新校审")
                self.issue_details.setPlainText('转换时的审核报告属于历史基线，不能作为编辑后工程的校审结果。')
            else:
                self.status.setText(f"真实转换结果：{source}\n{len(self.records)} 个对象 · {len(self.delivery['issues'])} 条审核问题\n" +
                    ('可创建工程工作层进行编辑；保留源 HANDLE 追溯。' if self.delivery['map_allowed'] else 'CRS 未确认或不一致；仅可检查属性，地图操作已禁用。'))
            self.object_details.setPlainText('点击地图或对象列表查看源 HANDLE、属性和证据。')
            if not self.delivery.get('working'):
                self.issue_details.setPlainText('问题直接来自本次转换审核报告；点击可定位的条目查看对应对象。')
        except (ValueError, OSError, KeyError, TypeError) as error:
            self.ready = False
            self.status.setText('转换/编辑上下文：'+str(error)+'\n场勘新设计与影像页可独立使用。')
            self.object_details.setPlainText('尚未加载可检查的转换结果。')
            self.issue_details.clear()
        self._set_actions()
        self._emit_context()
        if self.ready:
            # Rebuild only the list/details from *current* native FIDs. This
            # never replays an old selection across clear, delete or project
            # switches, and emits no removeSelection/selectByIds churn.
            self._select(sorted(self.layers.selected_uuids()), update_native=False)
        self.editor.refresh()
        normalize_work_tree(self.project)
        self.planner.refresh()
        self.operations.refresh()
        self.publication.refresh()

    def _set_actions(self):
        spatial = self.ready and self.delivery['map_allowed']
        self.actions['convert'].setEnabled(not self.busy)
        self.actions['open'].setEnabled(not self.busy)
        self.actions['visualize'].setEnabled(not self.busy)
        for key in ('select', 'extent'):
            self.actions[key].setEnabled(bool(spatial))
        self.actions['objects'].setEnabled(self.ready)
        self.actions['edit'].setEnabled(bool(spatial))
        for key in ('topology','growth','completion','trace','quantities','reliability','publication'):
            self.actions[key].setEnabled(bool(spatial and self.delivery.get('working')))
        self.actions['issues'].setEnabled(self.ready and bool(self.delivery['issues']))
        self.actions['clear'].setEnabled(bool(self.selected) or self.canvas.mapTool() is self.tool)
        for key, action in self.actions.items():
            action.setToolTip(action.text() if action.isEnabled() else self.status.text())
        self.summary.setText('  转换中…' if self.busy else f'  {len(self.records)} 个对象' if self.ready else '  等待结果工程')
        self.summary.setToolTip(self.status.text())
        if hasattr(self, 'map_guide'):
            self.map_guide.refresh()

    def _basemap(self, callback, mode):
        try:
            name = callback(mode)
            self.iface.messageBar().pushInfo('底图', name)
        except Exception as error:
            self.iface.messageBar().pushWarning('底图', str(error))

    def show_page(self, index):
        if not self.ready:
            return
        self.show()
        self.raise_()
        self.tabs.setCurrentIndex(index)

    def _page_changed(self, _index):
        # The chat has its own compact, expandable project context.
        self.status.setVisible(self.tabs.currentWidget() not in (self.agent, self.topology))
        if self.tabs.currentWidget() is self.topology:
            self.topology.resume()
            if self.topology.task is None and (self.topology.view is None or self.topology.stale):
                self.topology.refresh_current()

    def show_agent(self):
        self.show()
        self.raise_()
        self.tabs.setCurrentWidget(self.agent)

    def show_topology_visualization(self):
        self.toolbar.show()
        self.topology.resume()
        self.show()
        self.raise_()
        self.tabs.setCurrentWidget(self.topology)
        if self.topology.task is None and (self.topology.view is None or self.topology.stale):
            self.topology.refresh_current()

    def activate(self, checked=True):
        if not checked:
            self.clear_selection()
            return
        if not self.ready or not self.delivery['map_allowed']:
            return
        self.show_page(0)
        if self.canvas.mapTool() is not self.tool:
            self._previous_tool = self.canvas.mapTool()
            self.canvas.setMapTool(self.tool)
        self.actions['select'].setChecked(True)
        self._set_actions()

    def _restore_tool(self):
        if self.canvas.mapTool() is self.tool:
            if self._previous_tool is None or sip.isdeleted(self._previous_tool):
                self._previous_tool = QgsMapToolPan(self.canvas)
            self._restoring = True
            try:
                self.canvas.setMapTool(self._previous_tool)
            finally:
                self._restoring = False

    def _tool_deactivated(self):
        if not self._restoring:
            self.clear_selection(restore=False)

    def _map_hit(self, start, end, rectangle):
        try:
            self._select(self.layers.hit_test(start, end, rectangle))
        except Exception as error:
            self.clear_selection()
            self.status.setText(f'地图选择失败：{error}')

    def _list_selected(self):
        self._select([item.data(Qt.UserRole) for item in self.object_list.selectedItems()])

    def _select(self, refs, update_native=True):
        if not self.ready:
            return
        refs = list(dict.fromkeys(refs))
        if any(ref not in self.records for ref in refs):
            raise ValueError('对象已失效，请重新选择。')
        self.selected = refs
        self.generation += 1
        if update_native:
            self.layers.select(refs)
        self.object_list.blockSignals(True)
        self.object_list.clearSelection()
        for row in range(self.object_list.count()):
            item = self.object_list.item(row)
            item.setSelected(item.data(Qt.UserRole) in refs)
        self.object_list.blockSignals(False)
        details = []
        for ref in refs:
            record = self.records[ref]
            fields = '\n'.join(f"{key}: {'未知' if value is None else value}" for key, value in record['fields'].items())
            details.append(f"{record['code']} · {record['role']}\n来源：{record['source']}\nHANDLE：{record['handle']}\n对象 ID：{ref}\n\n{fields}")
        self.object_details.setPlainText('\n\n'.join(details) if details else '未选择对象。')
        self._set_actions()
        self._emit_context()

    def _issue_clicked(self, item):
        if not self.ready:
            return
        issue = item.data(Qt.UserRole)
        self._select(issue['object_ids'])
        located = bool(issue['object_ids'] and self.delivery['map_allowed'])
        if located:
            self.layers.zoom(issue['object_ids'])
        self.issue_details.setPlainText(f"{issue['message']}\n规则：{issue['rule_id']}\n级别：{issue['severity']}\n图层：{issue['layer']}\n源 HANDLE：{issue.get('handle') or '无'}\n\n" +
            ('已定位真实转换对象。' if located else '当前问题无可定位对象或 CRS 不可用。') +
            f"\n报告：{self.delivery['report_path']}")

    def clear_selection(self, *_args, restore=True):
        self.selected = []
        self.generation += 1
        self.layers.select([])
        self.tool.clean()
        if restore:
            self._restore_tool()
        if hasattr(self, 'object_list'):
            self.object_list.blockSignals(True)
            self.object_list.clearSelection()
            self.object_list.blockSignals(False)
            self.object_details.setPlainText('未选择对象。')
            self.issue_list.clearSelection()
            self.issue_details.clear()
            self._set_actions()
            self._emit_context()

    def agent_snapshot(self):
        if QThread.currentThread() != self.thread():
            raise RuntimeError('必须在 QGIS 主线程获取上下文。')
        if not self.ready:
            return {}
        return {'context_kind': 'conversion_snapshot_v1', 'view_id': self.view_id,
                'selection_generation': self.generation, 'fingerprint': self.delivery['fingerprint'],
                'project_path': self.project.fileName(), 'project_crs': self.project.crs().authid(),
                'source_sha256': self.delivery['manifest']['source']['sha256'], 'selection': list(self.selected)}

    def locate_from_snapshot(self, snapshot, object_ids):
        if QThread.currentThread() != self.thread() or not self.ready or not self.delivery['map_allowed']:
            return False
        if not snapshot or snapshot != self.agent_snapshot() or any(ref not in self.records for ref in object_ids):
            return False
        self._select(object_ids)
        self.layers.zoom(object_ids)
        self.show_page(0)
        return True

    def _emit_context(self):
        self.selectionContextChanged.emit(self.agent_snapshot())

    def closeEvent(self, event):
        self.topology.suspend()
        self.editor.stop_tools()
        self.clear_selection()
        super().closeEvent(event)

    def dispose(self):
        self.topology_popout.close()
        self.tabs.restore_all()
        self.multisource.dispose()
        self.cold.dispose()
        self.imagery.dispose()
        self.topology.dispose()
        self.map_guide.dispose()
        self.agent.dispose()
        self.publication.dispose()
        self.operations.dispose()
        self.planner.dispose()
        self.editor.dispose()
        self._refresh_timer.stop()
        for signal in self._connections:
            signal.disconnect(self._invalidate)
        self._connections = []
        for layer, name in self._layer_connections:
            if not sip.isdeleted(layer):
                try:
                    getattr(layer, name).disconnect(self._invalidate)
                except (TypeError, RuntimeError):
                    pass
        self._layer_connections = []
        self._drop()
        self.close()
        self.iface.removeDockWidget(self)
        self.iface.mainWindow().removeToolBar(self.toolbar)
        self.toolbar.deleteLater()
        self.deleteLater()
