"""Current-project topology, evidence and controlled design-preview panel."""
from copy import deepcopy
import json

from qgis.PyQt import sip
from qgis.PyQt.QtCore import Qt, QTimer
from qgis.PyQt.QtWidgets import (QAbstractItemView, QComboBox, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QPlainTextEdit, QPushButton,
    QSplitter, QTabWidget, QVBoxLayout, QWidget)
from qgis.core import QgsApplication, QgsCoordinateReferenceSystem, QgsTask, QgsVectorLayer

from cad2gis.design.live_network import build_network, fingerprint
from cad2gis.design.topology_view import build_declared_network, build_topology_view, filter_topology, focus_topology, layout_topology
from .topology_canvas import TopologyCanvas
from .topology_snapshot import capture_topology
from .network import _qgeometry


class TopologyPanel(QWidget):
    def __init__(self, workbench):
        super().__init__(workbench)
        self.wb, self.project, self.iface = workbench, workbench.project, workbench.iface
        self.context, self.view, self.task = None, None, None
        self.stale, self.closed = True, False
        self.generation, self._selection_guard = 0, False
        self._queued, self._network, self._candidates = False, None, []
        self._selected, self._connections, self._layer_connections = [], [], []
        layout = QVBoxLayout(self)
        buttons = QHBoxLayout()
        self.refresh_button = QPushButton('读取当前工程')
        self.refresh_button.setProperty('role', 'primary')
        fit = QPushButton('适合视图')
        self.expand_button = QPushButton('大窗口')
        self.design_button = QPushButton('进入设计')
        for widget in (self.refresh_button, fit, self.expand_button, self.design_button):
            buttons.addWidget(widget)
        layout.addLayout(buttons)
        self.status = QLabel('读取当前转换成果或工作层，无需先加载拓扑包。')
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.search = QLineEdit()
        self.search.setPlaceholderText('搜索编号、原图编号或 HANDLE，例如 PB242')
        layout.addWidget(self.search)
        filters = QHBoxLayout()
        self.scope = QComboBox()
        self.scope.addItem('全网', 'ALL')
        self.scope.addItem('选中对象邻域', 'NEIGHBOR')
        self.roots = QComboBox()
        self.roots.addItem('全部连通分量', None)
        self.relations = QComboBox()
        for title, mode in (('全部关系', 'ALL'), ('光缆与服务', 'OPTICAL'), ('承载与安装', 'FACILITY'),
                            ('光缆—承载关系', 'CARRIER'), ('缺失与候选补全', 'PENDING')):
            self.relations.addItem(title, mode)
        filters.addWidget(self.scope)
        filters.addWidget(self.roots)
        filters.addWidget(self.relations)
        layout.addLayout(filters)
        type_filters = QHBoxLayout()
        type_filters.addWidget(QLabel('承载类型'))
        self.carrier_type = QComboBox()
        self.carrier_type.addItem('全部承载类型', None)
        self.carrier_type.setEnabled(False)
        type_filters.addWidget(self.carrier_type)
        self.graph_summary = QLabel('')
        type_filters.addWidget(self.graph_summary, 1)
        layout.addLayout(type_filters)
        legend = QLabel('蓝：光缆　紫：服务　绿：地下　粉紫：立管　褐：架空　青：沿墙　灰：敷设关联　橙：待核\n虚线保留图层声明及待核状态；敷设、承载、安装关系不表示光纤接通。拖动仅调整布局。')
        legend.setWordWrap(True)
        layout.addWidget(legend)
        split = QSplitter(Qt.Vertical)
        self.graph = TopologyCanvas()
        split.addWidget(self.graph)
        lower = QSplitter(Qt.Horizontal)
        self.object_list = QListWidget()
        self.object_list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        lower.addWidget(self.object_list)
        tabs = QTabWidget()
        self.attributes, self.evidence, self.issues = (QPlainTextEdit() for _ in range(3))
        for widget, title in ((self.attributes, '对象'), (self.evidence, '连接与证据'), (self.issues, '问题')):
            widget.setReadOnly(True)
            tabs.addTab(widget, title)
        lower.addWidget(tabs)
        lower.setSizes([180, 420])
        split.addWidget(lower)
        split.setSizes([390, 230])
        layout.addWidget(split, 1)
        self.refresh_button.clicked.connect(self.refresh_current)
        fit.clicked.connect(self.graph.fit_view)
        self.expand_button.clicked.connect(self._toggle_large_view)
        self.design_button.clicked.connect(self._open_design)
        self.search.textChanged.connect(self._draw)
        self.scope.currentIndexChanged.connect(self._draw)
        self.roots.currentIndexChanged.connect(self._draw)
        self.relations.currentIndexChanged.connect(self._draw)
        self.carrier_type.currentIndexChanged.connect(self._draw)
        self.graph.objectsSelected.connect(self._graph_selected)
        self.object_list.itemSelectionChanged.connect(self._list_selected)
        self.resume()

    def _toggle_large_view(self):
        if self.wb.isFloating():
            self.wb.showNormal()
            self.wb.setFloating(False)
            self.expand_button.setText('大窗口')
        else:
            self.wb.setFloating(True)
            self.wb.resize(1200, 900)
            self.wb.showMaximized()
            self.expand_button.setText('回到侧栏')
        QTimer.singleShot(0, self.graph.fit_view)

    def resume(self):
        if self.closed or self._connections:
            return
        for name in ('cleared', 'readProject', 'layersAdded', 'layersRemoved', 'crsChanged', 'fileNameChanged'):
            signal = getattr(self.project, name)
            signal.connect(self._project_changed)
            self._connections.append((signal, self._project_changed))
        self._watch_layers()

    def _watch_layers(self):
        self._disconnect_layers()
        for layer in self.project.mapLayers().values():
            if not isinstance(layer, QgsVectorLayer):
                continue
            for name in ('dataSourceChanged', 'crsChanged', 'editingStarted', 'editingStopped',
                         'featureAdded', 'featureDeleted', 'geometryChanged', 'attributeValueChanged', 'dataChanged'):
                signal = getattr(layer, name, None)
                if signal is not None:
                    signal.connect(self.invalidate)
                    self._layer_connections.append((layer, name, self.invalidate))
            layer.selectionChanged.connect(self._map_selected)
            self._layer_connections.append((layer, 'selectionChanged', self._map_selected))

    def _disconnect_layers(self):
        # A bound signal can outlive its QgsVectorLayer wrapper after removal.
        # Retain the layer identity and check its C++ lifetime before access.
        for layer, name, slot in self._layer_connections:
            if sip.isdeleted(layer):
                continue
            try:
                getattr(layer, name).disconnect(slot)
            except (TypeError, RuntimeError):
                pass
        self._layer_connections = []

    def _project_changed(self, *_):
        if not self.closed:
            self._watch_layers()
            # Publishing analysis layers does not change the input network.
            # Still compare bindings: replacing a source with identical values
            # must not leave old native layer IDs in the selection index.
            if self.context:
                current = capture_topology(self.project)
                if all(current[key] == self.context[key] for key in
                       ('fingerprint', 'bindings', 'valid', 'scope')):
                    return
            self.invalidate()

    def invalidate(self, *_):
        if self.closed:
            return
        self.generation += 1
        self.stale = True
        self._candidates = []
        if self.task is not None:
            self.task.cancel()
        # Never keep a proposal visible after the source changed. Defer scene
        # replacement because invalidation can arrive during a native event.
        QTimer.singleShot(0, self._clear_stale_candidates)
        self.status.setText('已过期：当前图层、编辑状态或工程已变化。请点击“读取当前工程”。')

    def _clear_stale_candidates(self):
        if self.closed or not self.stale or not self.view:
            return
        self.view['candidates'] = {}
        self.view['candidate_edges'] = []
        self.view['suggestion_edges'] = []
        self._draw()

    def invalidate_design(self, *_):
        if self.closed:
            return
        if self._candidates:
            self._candidates = []
            self._rebuild()
            self.status.setText('设计条件已变化，候选预览已清除；现网视图保留。')

    def refresh_current(self):
        if self.closed:
            return
        self.resume()
        if self.task is not None:
            self._queued = True
            self.invalidate()
            self.status.setText('正在取消旧计算，随后读取最新工程…')
            return
        self.generation += 1
        generation = self.generation
        context = capture_topology(self.project)
        self.context = context
        self.stale, self._candidates = True, []
        self.status.setText('正在读取当前对象并校验连接…')
        if not context['valid']:
            self._network = build_declared_network(context['snapshot'])
            self.stale = False
            self._rebuild()
            return
        snapshot = context['snapshot']

        def work(task):
            return None if task.isCanceled() else build_network(snapshot)

        def done(error, result=None):
            if self.closed or sip.isdeleted(self):
                return
            self.task = None
            if generation == self.generation:
                current = capture_topology(self.project)
                if current['fingerprint'] != context['fingerprint']:
                    self.invalidate()
                elif result is not None or error:
                    self._network = result
                    if error:
                        self.context['diagnostics'] = [str(error)]
                        self.context['valid'] = False
                    self.stale = False
                    self._rebuild()
                    self._restore_design_result()
            if self._queued:
                self._queued = False
                QTimer.singleShot(0, self.refresh_current)

        self.task = QgsTask.fromFunction('FiberWeave 当前工程拓扑', work, on_finished=done)
        QgsApplication.taskManager().addTask(self.task)

    def _rebuild(self):
        if not self.context:
            return
        self.view = build_topology_view(self.context['snapshot'], self._network,
                                       diagnostics=self.context['diagnostics'], candidates=self._candidates)
        current_root = self.roots.currentData()
        self.roots.blockSignals(True)
        self.roots.clear()
        self.roots.addItem('全部连通分量', None)
        for node in self.view['nodes']:
            if node['role'] == 'SITE':
                self.roots.addItem(node['label'], node['id'])
        self.roots.setCurrentIndex(max(0, self.roots.findData(current_root)))
        self.roots.blockSignals(False)
        current_type = self.carrier_type.currentData()
        self.carrier_type.blockSignals(True)
        self.carrier_type.clear()
        self.carrier_type.addItem('全部承载类型', None)
        for row in self.view['carrier_types']:
            self.carrier_type.addItem(f'{row["label"]}（{row["count"]} 段）', row['type'])
        self.carrier_type.setCurrentIndex(max(0, self.carrier_type.findData(current_type)))
        self.carrier_type.blockSignals(False)
        label = '工作层' if self.context['scope'] == 'WORKING' else '转换成果' if self.context['scope'] == 'SOURCE' else '未验证地图对象'
        relation_label = '条关系（含图层声明）'
        self.status.setText(f'{label} · {len(self.view["objects"])} 对象 · {len(self.view["edges"])} {relation_label} · '
                            f'{len(self.view["associations"])} 条光缆承载引用 · {len(self.view["suggestion_edges"])} 个几何建议 · '
                            f'{len(self.view["issues"])} 项待核 · {len(self._candidates)} 个未采用候选' +
                            (' · 含未保存编辑' if self.context['snapshot'].get('unsaved') else '') +
                            ('\n来源：ORIGINE / EXTREMITE / BPE_CODE / CODE_PTC / CODE_INFRA；不能作为已核验设计输入。' if not self.context['valid'] else ''))
        self._draw()
        self._describe(self._selected)

    def _sync_selection(self):
        # A scene selection signal runs inside the item's mouse event. Clearing
        # that scene here deletes the receiver while Qt is still using it.
        if self.scope.currentData() == 'NEIGHBOR':
            QTimer.singleShot(0, self._draw)
            return
        self.graph.select_objects(self._selected)
        self.object_list.blockSignals(True)
        for index in range(self.object_list.count()):
            item = self.object_list.item(index)
            item.setSelected(item.data(Qt.UserRole) in self._selected)
        self.object_list.blockSignals(False)

    def _draw(self, *_):
        if not self.view or self.closed:
            return
        view, term = self.view, self.search.text().strip().casefold()
        matches = []
        if term:
            for identity, row in view['objects'].items():
                p = row.get('properties', {})
                words = [row.get('code'), row.get('role')] + [p.get(k) for k in ('HANDLE', 'ORIGINAL_ID', 'NOM', 'DISPLAY_LABEL')]
                if term in ' '.join(str(w or '') for w in words).casefold():
                    matches.append(identity)
        mode = self.relations.currentData()
        self.carrier_type.setEnabled(mode == 'CARRIER')
        self.roots.setEnabled(mode != 'CARRIER')
        filtered = filter_topology(view, mode, carrier_type=self.carrier_type.currentData() if mode == 'CARRIER' else None)
        shown = focus_topology(filtered, [self.roots.currentData()], hops=None) if mode != 'CARRIER' and self.roots.currentData() else filtered
        if term:
            shown = focus_topology(shown, matches, hops=1) if matches else {**shown, 'nodes': [], 'edges': [], 'candidate_edges': [], 'pending_edges': [], 'suggestion_edges': [], 'association_overlays': []}
        elif self.scope.currentData() == 'NEIGHBOR' and self._selected:
            shown = focus_topology(shown, self._selected, hops=1)
        self.graph.set_view(shown, layout_topology(shown))
        self.graph.select_objects(self._selected)
        memberships = sum(e['kind'] == 'CARRIER_USE' for e in shown['edges']) + len(shown.get('association_overlays', []))
        self.graph_summary.setText(f'当前图：{len(shown["nodes"])} 节点 · {memberships} 条光缆敷设关联')
        self.object_list.blockSignals(True)
        self.object_list.clear()
        unresolved = {o['id'] for o in view['unconnected_objects']}
        unresolved.update(i.get('object_id') for i in view['issues'])
        for identity, row in sorted(view['objects'].items(), key=lambda x: (x[1]['role'], x[1].get('code', ''), x[0])):
            if term and identity not in matches:
                continue
            item = QListWidgetItem(('待核 · ' if identity in unresolved else '') + row['role'] + ' · ' + str(row.get('code') or row.get('properties', {}).get('HANDLE') or '未编号'))
            item.setData(Qt.UserRole, identity)
            self.object_list.addItem(item)
            item.setSelected(identity in self._selected)
        self.object_list.blockSignals(False)

    def _describe(self, identities):
        if not self.view:
            return
        objects = [self.view['objects'][i] for i in identities if i in self.view['objects']]
        proposals = [self.view['candidates'][i] for i in identities if i in self.view['candidates']]
        all_edges = sum((self.view.get(k, []) for k in ('edges', 'candidate_edges', 'pending_edges', 'suggestion_edges')), [])
        edges = [e for e in all_edges if any(i in identities for i in (e['id'], e.get('object_id'), e['source'], e['target']))]
        related = set(identities) | {e.get('object_id') for e in edges}
        associations = [a for a in self.view['associations'] if a['source'] in related or a['target'] in related]
        # Include codes so reviewers can follow a reference without decoding internal IDs.
        relations = deepcopy(edges + associations)
        for relation in relations:
            for field in ('source', 'target', 'object_id'):
                row = self.view['objects'].get(relation.get(field), {})
                relation[field + '_code'] = row.get('code', '')
        self.attributes.setPlainText(json.dumps(objects + proposals, ensure_ascii=False, indent=2))
        evidence = {'connections': relations, 'field_provenance': [o.get('properties', {}).get('FIELD_PROVENANCE') for o in objects],
                    'fibre_records': '没有已绑定、已验证的逐纤接续资料；未知不等于可用。'}
        self.evidence.setPlainText(json.dumps(evidence, ensure_ascii=False, indent=2))
        relevant = [i for i in self.view['issues'] if not identities or not i.get('object_id') or i.get('object_id') in identities]
        self.issues.setPlainText(json.dumps(relevant, ensure_ascii=False, indent=2))

    def _list_selected(self):
        identities = [i.data(Qt.UserRole) for i in self.object_list.selectedItems()]
        self._graph_selected(identities)

    def _graph_selected(self, identities):
        self._selected = list(identities)
        self._describe(identities)
        if self.stale or not self.context or not self.context['map_allowed']:
            return
        mapped = set(identities)
        for relation in self.view['associations']:
            if relation['source'] in identities or relation['target'] in identities:
                mapped.update((relation['source'], relation['target']))
        for identity in identities:
            for edge in self.view['edges'] + self.view['candidate_edges'] + self.view['pending_edges'] + self.view['suggestion_edges']:
                if identity in (edge['id'], edge.get('object_id')):
                    mapped.update((edge['source'], edge['target']))
        by_layer = {}
        for identity in mapped:
            binding = self.context['bindings'].get(identity)
            if binding:
                by_layer.setdefault(binding['layer_id'], []).append(binding['fid'])
        self._selection_guard = True
        try:
            layer_ids = {b['layer_id'] for b in self.context['bindings'].values()}
            for layer_id in layer_ids:
                layer = self.project.mapLayer(layer_id)
                if layer is not None:
                    layer.selectByIds(sorted(set(by_layer.get(layer_id, []))))
            for layer_id, fids in by_layer.items():
                layer = self.project.mapLayer(layer_id)
                self.iface.mapCanvas().zoomToSelected(layer)
                self.iface.mapCanvas().flashFeatureIds(layer, fids)
            for identity in identities:
                proposal = self.view['candidates'].get(identity)
                if proposal and proposal.get('geometry'):
                    geometry = _qgeometry(proposal['geometry'])
                    self.iface.mapCanvas().flashGeometries([geometry], QgsCoordinateReferenceSystem(self.context['snapshot']['crs']))
        finally:
            self._selection_guard = False
        self._sync_selection()

    def _map_selected(self, *_):
        if self._selection_guard or self.stale or not self.context:
            return
        selected = []
        native = {}
        for identity, binding in self.context['bindings'].items():
            layer = self.project.mapLayer(binding['layer_id'])
            if layer is not None:
                native.setdefault(layer.id(), set(layer.selectedFeatureIds()))
                if binding['fid'] in native[layer.id()]:
                    selected.append(identity)
        self._selected = selected
        self._draw()
        self._describe(selected)

    def set_design_result(self, snapshot, plan):
        if self.closed or self.stale or not self.context:
            return
        base = {**snapshot, 'objects': [o for o in snapshot['objects'] if o['role'] != 'ROAD'],
                'source_crs': {k: v for k, v in snapshot.get('source_crs', {}).items() if k != 'ROAD'}}
        if fingerprint(base) != self.context['fingerprint'] or plan.get('fingerprint') != fingerprint(snapshot):
            return
        if 'edges' in plan:
            self._network = deepcopy(plan)
        self._candidates = deepcopy(plan.get('candidates', []))
        self._rebuild()

    def _restore_design_result(self):
        planner = self.wb.planner
        if planner.snapshot is not None and planner.result is not None:
            try:
                if planner.result.get('options') == planner.options():
                    self.set_design_result(planner.snapshot, planner.result)
            except (ValueError, RuntimeError):
                pass

    def _open_design(self):
        if self.context and self.context['scope'] == 'WORKING' and not self.stale and self.context['valid']:
            self.wb.planner.show_mode('COMPLETION')
        else:
            self.wb.show_page(2)
            self.iface.messageBar().pushInfo('设计工作副本', '请先点击“创建工程工作层”，再进入设计。')

    def suspend(self):
        self.generation += 1
        self.stale, self._queued = True, False
        if self.task is not None:
            self.task.cancel()
        self._disconnect_layers()
        for signal, slot in self._connections:
            try:
                signal.disconnect(slot)
            except (TypeError, RuntimeError):
                pass
        self._connections, self._layer_connections = [], []

    def dispose(self):
        if not self.closed:
            self.closed = True
            self.suspend()
