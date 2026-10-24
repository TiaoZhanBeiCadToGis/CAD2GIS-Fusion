"""Compact engineering editor, backed by actual QGIS layers and undo stacks."""
from datetime import datetime
from pathlib import Path

from qgis.PyQt import sip
from qgis.PyQt.QtCore import Qt, QVariant
from qgis.PyQt.QtWidgets import (QAction, QComboBox, QFormLayout, QHBoxLayout,
    QLabel, QLineEdit, QMessageBox, QPushButton, QTableWidget, QTableWidgetItem,
    QToolBar, QUndoView, QVBoxLayout, QWidget)
from qgis.core import (Qgis, QgsApplication, QgsFeatureRequest, QgsGeometry,
    QgsPointXY, QgsRectangle, QgsSnappingConfig, QgsTolerance)
from qgis.gui import QgsMapToolPan

from ..map_tools.draw import DrawGeometryTool
from ..map_tools.inspect import InspectMapTool
from .delivery import _plain
from .editing import EditSession, ORDER, PROTECTED, create_working_copy, working_layers
from .layers import NAMES


class GeometryEditor(QWidget):
    def __init__(self, workbench):
        super().__init__()
        self.wb, self.iface, self.project, self.canvas = workbench, workbench.iface, workbench.project, workbench.canvas
        self.session = EditSession(self.project)
        self._bound, self._draw, self._snap_before, self._native_tool = None, None, None, None
        self._loading = False
        self.project.layersWillBeRemoved.connect(self._layers_removing)
        self.select_tool = InspectMapTool(self.canvas, self._hit, self.stop_tools, lambda: None)
        layout = QVBoxLayout(self)
        self.intro = QLabel('在转换结果上创建可持续编辑的工程工作层。新增、修改、删除先进入编辑缓冲，校验后保存。')
        self.intro.setWordWrap(True)
        layout.addWidget(self.intro)
        self.create_button = QPushButton('创建工程工作层')
        self.create_button.setProperty('role', 'primary')
        self.create_button.clicked.connect(lambda: self.run(self.create))
        layout.addWidget(self.create_button)
        form = QFormLayout()
        self.role = QComboBox()
        for role in ORDER:
            self.role.addItem(f'{NAMES[role]} · {role}', role)
        self.role.activated.connect(lambda *_: self.run(self.begin))
        form.addRow('设施类型', self.role)
        self.prefix = QLineEdit('FW')
        self.prefix.setMaxLength(16)
        self.prefix.setToolTip('新图元自动编号：前缀－图层－序号；同一图层内唯一')
        form.addRow('新编号前缀', self.prefix)
        layout.addLayout(form)
        self.tools = QToolBar()
        self.tools.setToolButtonStyle(Qt.ToolButtonIconOnly)
        self.actions = {}
        for key, text, icon, callback in (
            ('begin', '开始编辑当前类型', 'mActionToggleEditing.svg', self.begin),
            ('draw', '绘制图元：左键落点，右键或 Enter 完成', 'mActionAdd.svg', self.draw),
            ('select', '选择当前图层图元：点选或框选', 'mActionSelectRectangle.svg', self.select),
            ('move', '移动图元：拖动选中对象，支持吸附', 'mActionMoveFeature.svg', self.move),
            ('vertex', '调整顶点：移动、插入或删除顶点', 'mActionVertexTool.svg', self.vertex),
            ('delete', '删除选中图元（可撤销）', 'mActionDeleteSelected.svg', self.delete),
            ('undo', '撤销本次编辑', 'mActionUndo.svg', self.undo),
            ('redo', '重做本次编辑', 'mActionRedo.svg', self.redo),
            ('save', '校验并保存图层和工程', 'mActionSaveEdits.svg', self.save),
            ('rollback', '放弃当前图层未保存修改', 'mActionRollbackEdits.svg', self.rollback),
        ):
            action = QAction(QgsApplication.getThemeIcon('/' + icon), text, self)
            action.setObjectName('FiberWeave_edit_' + key)
            action.setToolTip(text)
            action.triggered.connect(lambda _checked=False, fn=callback: self.run(fn))
            self.actions[key] = action
            self.tools.addAction(action)
        layout.addWidget(self.tools)
        self.hint = QLabel('先创建工作层，再选择设施类型。')
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        self.selection_label = QLabel('未选择图元')
        layout.addWidget(self.selection_label)
        self.attributes = QTableWidget(0, 2)
        self.attributes.setHorizontalHeaderLabels(['字段', '值'])
        self.attributes.setColumnWidth(0, 165)
        self.attributes.horizontalHeader().setStretchLastSection(True)
        self.attributes.verticalHeader().hide()
        self.attributes.setMinimumHeight(180)
        layout.addWidget(self.attributes, 1)
        self.apply_button = QPushButton('应用属性修改')
        self.apply_button.clicked.connect(lambda: self.run(self.apply_attributes))
        layout.addWidget(self.apply_button)
        self.history = QUndoView()
        self.history.setEmptyLabel('本次编辑起点')
        self.history.setMaximumHeight(110)
        layout.addWidget(self.history)
        self.state = QLabel()
        self.state.setWordWrap(True)
        layout.addWidget(self.state)
        self.refresh()

    def run(self, callback):
        try:
            callback()
        except Exception as error:
            self.hint.setText(str(error))
            self.iface.messageBar().pushWarning('图元编辑', str(error))
        self.update_state()

    def refresh(self):
        if self.session.layer is not None and (sip.isdeleted(self.session.layer) or
                self.project.mapLayer(self.session.layer.id()) is None):
            self.stop_tools()
            self._unbind()
            self.session.layer = None
            self.history.setStack(None)
            self.attributes.setRowCount(0)
            self.selection_label.setText('未选择图元')
        roles = working_layers(self.project)
        self.session.attach()
        self.create_button.setVisible(not bool(roles))
        if roles:
            self.intro.setText('工程工作层 · 支持点、线、面\n吸附表示几何对齐；保存后需重新生成拓扑并执行工程校审。')
        self.role.setEnabled(bool(roles))
        self.update_state()

    def create(self):
        if not self.wb.ready:
            raise ValueError('请先打开完整的 CAD 转换结果工程。')
        directory = self.wb.delivery['manifest_path'].parent / 'engineering' / datetime.now().strftime('%Y%m%d-%H%M%S-%f')
        result = create_working_copy(self.project, self.wb.delivery, directory)
        self.wb.refresh()
        self.refresh()
        self.begin()
        self.hint.setText(f'工程工作层已创建。保存位置：{result["project"]}')

    def begin(self):
        role = self.role.currentData()
        try:
            layer = self.session.begin(role)
        except Exception:
            if self.session.layer is not None and not sip.isdeleted(self.session.layer):
                self.role.setCurrentIndex(self.role.findData(self.session.layer.customProperty('fiberweave/edit_role')))
            raise
        self.stop_tools()
        if self._bound is not layer:
            self._unbind()
            self._bound = layer
            layer.selectionChanged.connect(self.render_attributes)
            layer.undoStack().indexChanged.connect(self.update_state)
            layer.editingStopped.connect(self.update_state)
        self.history.setStack(layer.undoStack())
        self.iface.setActiveLayer(layer)
        node = self.project.layerTreeRoot().findLayer(layer.id())
        node.setItemVisibilityCheckedParentRecursive(True)
        self._enable_snapping()
        self.hint.setText('选择绘制、移动或顶点工具；修改完成后点击磁盘图标校验保存。')
        self.render_attributes()
        self.update_state()
        return layer

    def _enable_snapping(self):
        if self._snap_before is None:
            self._snap_before = QgsSnappingConfig(self.project.snappingConfig())
        config = QgsSnappingConfig(self.project.snappingConfig())
        config.setEnabled(True)
        config.setMode(QgsSnappingConfig.AdvancedConfiguration)
        roles = working_layers(self.project)
        for layer in self.project.mapLayers().values():
            if hasattr(layer, 'geometryType'):
                settings = QgsSnappingConfig.IndividualLayerSettings(
                    layer in roles.values(), Qgis.SnappingType.Vertex | Qgis.SnappingType.Segment,
                    12, QgsTolerance.Pixels)
                config.setIndividualLayerSettings(layer, settings)
        self.project.setSnappingConfig(config)

    def _layers_removing(self,ids):
        # A saved snapping configuration owns raw layer references. Prune them
        # while the layers are still alive, before restoring the config later.
        if self._snap_before is not None:
            self._snap_before.removeLayers([layer for identity in ids
                if (layer := self.project.mapLayer(identity)) is not None])

    def _active(self):
        layer = self.session.layer
        if layer is None or sip.isdeleted(layer) or not layer.isEditable():
            return self.begin()
        self.iface.setActiveLayer(layer)
        self._enable_snapping()
        return layer

    def draw(self):
        layer = self._active()
        self._dispose_draw()
        self._draw = DrawGeometryTool(self.canvas, layer, self._accept, self.stop_tools, self.hint.setText)
        self.canvas.setMapTool(self._draw)
        self.hint.setText('左键落点；线/面右键或 Enter 完成；退格删除上一点；Esc 取消。')

    def _accept(self, geometry):
        try:
            fid = self.session.add_geometry(geometry, prefix=self.prefix.text())
            self.session.layer.selectByIds([fid])
            self.hint.setText('已加入编辑缓冲。可在下方填写属性，再校验保存。')
            self.render_attributes()
            self.update_state()
            return True
        except Exception as error:
            self.hint.setText(str(error))
            return False

    def select(self):
        self._active()
        self.canvas.setMapTool(self.select_tool)
        self.hint.setText('点选或拖框选择当前图层；Ctrl 可累加选择。')

    def _hit(self, start, end, rectangle):
        layer = self.session._require()
        if rectangle:
            area = QgsRectangle(self.select_tool.toLayerCoordinates(layer, start), self.select_tool.toLayerCoordinates(layer, end))
        else:
            from qgis.PyQt.QtCore import QPoint
            area = QgsRectangle(self.select_tool.toLayerCoordinates(layer, end-QPoint(12, 12)),
                                self.select_tool.toLayerCoordinates(layer, end+QPoint(12, 12)))
        target = QgsGeometry.fromRect(area)
        hits = [f for f in layer.getFeatures(QgsFeatureRequest().setFilterRect(area)) if f.geometry().intersects(target)]
        if not rectangle and hits:
            point = QgsGeometry.fromPointXY(self.select_tool.toLayerCoordinates(layer, end))
            hits = [min(hits, key=lambda f: f.geometry().distance(point))]
        from qgis.PyQt.QtWidgets import QApplication
        ids = set(layer.selectedFeatureIds()) if QApplication.keyboardModifiers() & Qt.ControlModifier else set()
        layer.selectByIds(list(ids | {f.id() for f in hits}))

    def move(self):
        self._active()
        self.iface.actionMoveFeature().trigger()
        self._native_tool = self.canvas.mapTool()
        self.hint.setText('拖动图元改变位置；该操作进入 QGIS 原生撤销历史。')

    def vertex(self):
        self._active()
        self.iface.actionVertexTool().trigger()
        self._native_tool = self.canvas.mapTool()
        self.hint.setText('使用 QGIS 顶点工具调整折点；完成后使用本面板“校验并保存”。')

    def delete(self):
        self.session.delete(self.session._require().selectedFeatureIds())
        self.render_attributes()

    def undo(self):
        self.session._require().undoStack().undo()
        self.render_attributes()

    def redo(self):
        self.session._require().undoStack().redo()
        self.render_attributes()

    def save(self):
        self.stop_tools()
        self.session.save()
        self.wb.refresh()
        self.hint.setText('图元及工程已保存；拓扑、工程量与校审结果需基于最新工作层重新计算。')

    def rollback(self):
        layer = self.session._require()
        if layer.isModified() and QMessageBox.question(self, '放弃未保存修改',
            '放弃当前图层本次编辑？已保存的数据不会受影响。',
            QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Cancel) != QMessageBox.Discard:
            return
        self.stop_tools()
        self.session.rollback()
        self.wb.refresh()
        self.hint.setText('已恢复到当前图层上次保存的状态。')

    def render_attributes(self, *_):
        self.update_state()
        layer = self.session.layer
        self.attributes.setRowCount(0)
        self.apply_button.setEnabled(False)
        if layer is None or sip.isdeleted(layer):
            return
        selected = layer.selectedFeatures()
        self.selection_label.setText(f'已选择 {len(selected)} 个图元' + (' · 单选可编辑属性' if len(selected) != 1 else ''))
        if len(selected) != 1:
            return
        feature = selected[0]
        for index, field in enumerate(layer.fields()):
            name, value = field.name(), _plain(feature[field.name()])
            row = self.attributes.rowCount()
            self.attributes.insertRow(row)
            label = QTableWidgetItem(field.alias() or name)
            label.setData(Qt.UserRole, name)
            label.setToolTip(name)
            label.setFlags(label.flags() & ~Qt.ItemIsEditable)
            self.attributes.setItem(row, 0, label)
            item = QTableWidgetItem('' if value is None else str(value))
            item.setData(Qt.UserRole, value)
            if name in PROTECTED or name.startswith('SOURCE_') or not layer.isEditable():
                item.setFlags(item.flags() & ~Qt.ItemIsEditable)
                item.setToolTip('来源或稳定身份字段，只读')
            self.attributes.setItem(row, 1, item)
        self.apply_button.setEnabled(layer.isEditable())

    def apply_attributes(self):
        layer = self.session._require()
        if layer.selectedFeatureCount() != 1:
            raise ValueError('请选择一个对象后修改属性。')
        changes = {}
        for row in range(self.attributes.rowCount()):
            item = self.attributes.item(row, 1)
            if not item.flags() & Qt.ItemIsEditable:
                continue
            name = self.attributes.item(row, 0).data(Qt.UserRole)
            text, previous = item.text().strip(), item.data(Qt.UserRole)
            if text == ('' if previous is None else str(previous)):
                continue
            field = layer.fields().field(name)
            value = None if not text else text
            if value is not None and field.type() in (QVariant.Int, QVariant.LongLong, QVariant.UInt, QVariant.ULongLong):
                value = int(text)
            elif value is not None and field.type() == QVariant.Double:
                value = float(text)
            changes[name] = value
        if changes:
            self.session.change_attributes(layer.selectedFeatureIds()[0], changes)
            self.hint.setText('属性已进入编辑缓冲，可撤销；点击保存写入数据源。')
        self.render_attributes()

    def update_state(self, *_):
        roles = working_layers(self.project)
        layer = self.session.layer
        active = layer is not None and not sip.isdeleted(layer) and self.project.mapLayer(layer.id()) is not None
        editing = active and layer.isEditable()
        for key, action in self.actions.items():
            action.setEnabled(bool(roles) if key in ('begin', 'draw', 'select', 'move', 'vertex') else bool(editing))
        self.actions['delete'].setEnabled(bool(editing and layer.selectedFeatureCount()))
        self.actions['undo'].setEnabled(bool(editing and layer.undoStack().canUndo()))
        self.actions['redo'].setEnabled(bool(editing and layer.undoStack().canRedo()))
        self.apply_button.setEnabled(bool(editing and layer.selectedFeatureCount() == 1))
        self.state.setText(f'{layer.name()} · {layer.featureCount()} 个图元 · ' +
            ('有未保存修改' if layer.isModified() else '编辑中' if editing else '已保存') if active else '尚未开始编辑')

    def _dispose_draw(self):
        if self._draw is not None:
            if self.canvas.mapTool() is self._draw:
                self.canvas.setMapTool(QgsMapToolPan(self.canvas))
            self._draw.dispose()
            self._draw = None

    def stop_tools(self):
        self._dispose_draw()
        if self.canvas.mapTool() is self.select_tool or self._native_tool is not None and self.canvas.mapTool() is self._native_tool:
            self.canvas.setMapTool(QgsMapToolPan(self.canvas))
        self._native_tool = None
        if self._snap_before is not None:
            self.project.setSnappingConfig(self._snap_before)
            self._snap_before = None

    def _unbind(self):
        if self._bound is not None and not sip.isdeleted(self._bound):
            for signal, callback in ((self._bound.selectionChanged, self.render_attributes),
                    (self._bound.undoStack().indexChanged, self.update_state),
                    (self._bound.editingStopped, self.update_state)):
                try:
                    signal.disconnect(callback)
                except (TypeError, RuntimeError):
                    pass
        self._bound = None

    def dispose(self):
        self.project.layersWillBeRemoved.disconnect(self._layers_removing)
        self.stop_tools()
        self._unbind()
        self.session.dispose()
