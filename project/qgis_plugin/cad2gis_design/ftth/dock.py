"""Map-first FTTH tools using native QGIS feature digitizing and edit buffers."""
from pathlib import Path
from datetime import datetime
import json
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (QDockWidget,QWidget,QVBoxLayout,QHBoxLayout,QFormLayout,QLabel,QPushButton,QComboBox,QLineEdit,QTabWidget,QScrollArea,QTableWidget,QTableWidgetItem,QAbstractItemView,QPlainTextEdit,QSplitter,QFileDialog,QInputDialog,QMessageBox,QCheckBox)
from qgis.core import QgsProject,QgsGeometry,QgsCoordinateReferenceSystem,QgsSnappingConfig,QgsTolerance,Qgis
from qgis.gui import QgsMapToolDigitizeFeature,QgsMapToolCapture,QgsMapToolPan
from cad2gis.ftth.workspace import Workspace,plain
from cad2gis.ftth.profile import NAMES,DEVICES,RELATIONS
from .forms import ImportLayersDialog

REL_NAMES={'CABLE_START':'光缆起点','CABLE_END':'光缆终点','CARRIER_START':'承载起点技术点','CARRIER_END':'承载终点技术点','CABLE_CARRIER':'光缆使用承载段','BOX_SUPPORT':'箱盒安装技术点','BOX_UPSTREAM':'箱盒上游光缆','BUILDING_SERVICE':'建筑服务箱盒','PM':'归属PM','NRO':'归属NRO','AREA':'对象服务区域','ZONE_PM':'ZPM对应PM','ZONE_NRO':'ZNRO对应NRO'}

class FtthDock(QDockWidget):
    def __init__(self,iface,*,project=None):
        super().__init__('FiberWeave · FTTH工程绘制',iface.mainWindow());self.setObjectName('FiberWeaveFtthDesignDock');self.iface=iface;self.project=project or QgsProject.instance();self.canvas=iface.mapCanvas();self.ws=None;self.tool=None;self.selected=None;self._loading=False;self._capture_spec=None
        self.setMinimumSize(380,360);self.setFeatures(QDockWidget.DockWidgetClosable|QDockWidget.DockWidgetFloatable|QDockWidget.DockWidgetMovable)
        root=QWidget();layout=QVBoxLayout(root);self.setWidget(root)
        row=QHBoxLayout();layout.addLayout(row)
        for text,fn in [('新建',self.new_workspace),('打开',self.open_workspace),('导入副本',self.import_layers),('关闭工程',self.close_workspace),('独立大窗',self.popout)]:self.button(row,text,fn)
        self.location=QLabel('从空白工程、转换成果或算法候选开始');self.location.setWordWrap(True);layout.addWidget(self.location)
        self.tabs=QTabWidget();layout.addWidget(self.tabs,1)
        drawing=QWidget();form=QFormLayout(drawing);self.role=QComboBox()
        for role in DEVICES:self.role.addItem(NAMES[role],role)
        self.subtype=QComboBox();self.role.currentIndexChanged.connect(self.role_changed);form.addRow('设备类别',self.role);form.addRow('设备模板',self.subtype)
        self.capacity=QLineEdit();self.capacity.setPlaceholderText('未知可留空；箱盒端口/光缆芯数');self.demand=QLineEdit();self.demand.setPlaceholderText('建筑户数未知可留空')
        form.addRow('容量/芯数',self.capacity);form.addRow('建筑需求',self.demand);self.button(form,'连续放置设备',self.start_device)
        self.mode=QComboBox()
        for text,value in [('地下','UNDERGROUND'),('架空','AERIAL'),('沿墙','FACADE'),('楼内（平面参考长度）','INDOOR'),('尚未确定','UNKNOWN')]:self.mode.addItem(text,value)
        form.addRow('敷设方式',self.mode);self.start=QComboBox();self.end=QComboBox();form.addRow('起点设备/技术点',self.start);form.addRow('终点设备/技术点',self.end)
        row=QHBoxLayout();self.button(row,'起点←所选',lambda:self.use_selected(self.start));self.button(row,'终点←所选',lambda:self.use_selected(self.end));form.addRow(row)
        self.button(form,'绘制承载设施',self.start_carrier);self.button(form,'沿所选承载布光缆',self.lay_cable);self.button(form,'自由光缆草稿（待补承载）',self.start_free_cable)
        self.zone=QComboBox();self.zone.addItem('PM服务区','ZPM');self.zone.addItem('NRO服务区','ZNRO');self.root=QComboBox();form.addRow('分区类型',self.zone);form.addRow('所属站点',self.root);self.button(form,'绘制服务区',self.start_zone)
        self.button(form,'启用工作层原生捕捉',self.enable_snapping);self.button(form,'结束地图工具',self.stop_tool);self.tabs.addTab(self.scroll(drawing),'工程绘制')
        relation=QWidget();rf=QFormLayout(relation);self.rel_kind=QComboBox()
        for k in RELATIONS:self.rel_kind.addItem(REL_NAMES[k],k)
        self.rel_source=QComboBox();self.rel_target=QComboBox();self.rel_pos=QLineEdit('0');self.rel_entry=QCheckBox('作为建筑入口箱盒');self.rel_units=QLineEdit();self.rel_units.setPlaceholderText('分配户数可留空')
        for label,widget in [('关系',self.rel_kind),('源对象',self.rel_source),('目标对象',self.rel_target),('承载段序（从0开始）',self.rel_pos),('服务户数',self.rel_units)]:rf.addRow(label,widget)
        rf.addRow(self.rel_entry);self.button(rf,'源对象←所选',lambda:self.use_selected(self.rel_source));self.button(rf,'目标对象←所选',lambda:self.use_selected(self.rel_target));self.button(rf,'建立/修改关系',self.bind_relation);self.tabs.addTab(self.scroll(relation),'关系配置')
        editor=QWidget();el=QVBoxLayout(editor);self.search=QLineEdit();self.search.setPlaceholderText('按编号/角色筛选对象');self.search.textChanged.connect(self.refresh_objects);el.addWidget(self.search)
        self.objects=QTableWidget(0,3);self.objects.setHorizontalHeaderLabels(['类型','编号','状态']);self.objects.setSelectionBehavior(QAbstractItemView.SelectRows);self.objects.setSelectionMode(QAbstractItemView.ExtendedSelection);self.objects.setEditTriggers(QAbstractItemView.NoEditTriggers);self.objects.horizontalHeader().setStretchLastSection(True);self.objects.itemSelectionChanged.connect(self.selection_changed)
        split=QSplitter(Qt.Vertical);split.addWidget(self.objects);self.properties=QTableWidget(0,2);self.properties.setHorizontalHeaderLabels(['业务属性','值']);self.properties.horizontalHeader().setStretchLastSection(True);split.addWidget(self.properties);el.addWidget(split,1)
        row=QHBoxLayout();self.button(row,'应用属性',self.apply_properties);self.button(row,'定位',self.locate);self.button(row,'清除选择',self.clear_selection);el.addLayout(row)
        row=QHBoxLayout();self.button(row,'原生移动',lambda:self.native_tool('actionMoveFeature'));self.button(row,'原生顶点',lambda:self.native_tool('actionVertexTool'));self.button(row,'删除',self.remove_selection);el.addLayout(row)
        row=QHBoxLayout();self.button(row,'分段承载',self.start_split);self.button(row,'采用几何长度',self.use_geometry);self.button(row,'解除设计锁定',self.unlock);el.addLayout(row);self.tabs.addTab(editor,'对象编辑')
        report=QWidget();rl=QVBoxLayout(report);row=QHBoxLayout();self.button(row,'检查当前设计',self.check_design);self.button(row,'导出完整研究包',lambda:self.export(False));self.button(row,'正式交付预检',lambda:self.export(True));rl.addLayout(row);self.details=QPlainTextEdit();self.details.setReadOnly(True);rl.addWidget(self.details);self.tabs.addTab(report,'校验与依据')
        row=QHBoxLayout();self.button(row,'撤销工程操作',self.undo);self.button(row,'重做',self.redo);self.button(row,'校验并保存',self.save);layout.addLayout(row)
        self.status=QLabel();self.status.setWordWrap(True);layout.addWidget(self.status);self.role_changed();self.refresh()

    @staticmethod
    def scroll(body):
        area=QScrollArea();area.setWidgetResizable(True);area.setWidget(body);return area

    def button(self,layout,text,fn):
        button=QPushButton(text);button.clicked.connect(lambda _=False:self.run(fn));layout.addRow(button) if isinstance(layout,QFormLayout) else layout.addWidget(button);return button

    def run(self,fn):
        try:return fn()
        except Exception as e:self.status.setText(str(e));QMessageBox.warning(self,'FTTH操作未完成',str(e))

    def require(self):
        if not self.ws or self.ws.closed:raise ValueError('请先新建或打开FTTH工程。')
        return self.ws

    def set_workspace(self,workspace):
        if self.ws and self.ws is not workspace:raise ValueError('请先关闭或保存当前工作区，避免同一窗口混入两套编辑数据。')
        self.ws=workspace;workspace.events.changed.connect(self.refresh);workspace.events.error.connect(self.show_error)
        from .save_guard import SaveGuard
        self.save_guard=SaveGuard(self.iface,workspace);self._selection_connections=[]
        for role,layer in workspace.layers.items():
            fn=lambda *_,r=role:self.map_selection(r);layer.selectionChanged.connect(fn);self._selection_connections.append((layer.selectionChanged,fn))
        self.refresh()

    def detach_workspace(self):
        self.stop_tool()
        if getattr(self,'save_guard',None):self.save_guard.dispose();self.save_guard=None
        for signal,fn in getattr(self,'_selection_connections',[]):
            try:signal.disconnect(fn)
            except (TypeError,RuntimeError):pass
        self._selection_connections=[]
        if self.ws:
            for signal,fn in [(self.ws.events.changed,self.refresh),(self.ws.events.error,self.show_error)]:
                try:signal.disconnect(fn)
                except (RuntimeError,TypeError):pass
        ws=self.ws;self.ws=None;return ws

    def map_selection(self,role):
        if not self.ws or self._loading:return
        features=self.ws.layers[role].selectedFeatures()
        if features:self.selected=str(features[0]['fw_uuid']);self.render_properties()

    def prepare_workspace_close(self):
        """Collect the decision without discarding or detaching any editor state."""
        if not self.ws or not self.ws.group.modifiedLayers():return 'save'
        result=QMessageBox.question(self,'关闭FTTH工程','有未保存的工程修改。保存、明确放弃，或取消关闭？',QMessageBox.Save|QMessageBox.Discard|QMessageBox.Cancel,QMessageBox.Cancel)
        decision={QMessageBox.Save:'save',QMessageBox.Discard:'discard'}.get(result,'cancel')
        if decision=='cancel':raise ValueError('已取消关闭，未保存编辑仍保留。')
        if decision=='save':self.ws.save()
        return decision

    def close_workspace(self,*,decision=None):
        if not self.ws:return
        w=self.ws
        if decision is None:decision=self.prepare_workspace_close()
        if w.group.modifiedLayers():
            if decision=='save':w.save()
            elif decision!='discard':raise ValueError('已取消关闭，未保存编辑仍保留。')
        self.detach_workspace();w.close(discard=decision=='discard');self.selected=None;self.refresh()

    def closeEvent(self,event):
        # Closing a dock hides its tools. It never closes/discards its workspace.
        self.stop_tool();event.accept()

    def show_error(self,message):self.status.setText(message)
    def popout(self):self.setFloating(True);self.setWindowFlag(Qt.WindowMaximizeButtonHint,True);self.resize(680,850);self.show()

    def new_workspace(self):
        if self.ws:raise ValueError('已有工作区，请另开QGIS窗口或关闭当前FTTH工作区。')
        parent=QFileDialog.getExistingDirectory(self,'选择新工程父目录')
        if not parent:return
        crs,ok=QInputDialog.getText(self,'工程坐标系','明确输入EPSG（不依据图形猜测）',text=self.project.crs().authid() or '')
        if not ok:return
        name,ok=QInputDialog.getText(self,'工程名称','新工程名称',text='FTTH_'+datetime.now().strftime('%Y%m%d_%H%M%S'))
        if ok:
            if not name.strip() or any(c in name for c in '/\\:'):raise ValueError('名称不应包含路径分隔符。')
            self.set_workspace(Workspace.create(Path(parent)/name,self.project,crs,name=name))

    def open_workspace(self):
        if self.ws:raise ValueError('当前窗口已有FTTH工作区。')
        folder=QFileDialog.getExistingDirectory(self,'打开已有FTTH工作区')
        if folder:self.set_workspace(Workspace.open(folder,self.project))

    def import_layers(self):
        w=self.require();dialog=ImportLayersDialog(self.project,w.schema,self)
        if dialog.exec_():
            result=w.import_layers(dialog.mapping(),field_map=dialog.field_maps,source_kind=dialog.kind.currentData(),lock_points=dialog.lock.isChecked());self.details.setPlainText(json.dumps(result,ensure_ascii=False,indent=2));self.refresh()

    def role_changed(self,*_):
        self.stop_tool();self.subtype.clear();self.subtype.addItems(DEVICES[self.role.currentData()])

    def number(self,widget):return int(widget.text()) if widget.text().strip() else None
    def selected_uid(self):
        if not self.selected:raise ValueError('请先在对象列表选择对象。')
        return self.selected

    def start_capture(self,role,kind,spec):
        w=self.require();self.stop_tool();self.iface.setActiveLayer(w.layers[role]);self._capture_spec=spec;self._capture_kind=kind
        self.tool=QgsMapToolDigitizeFeature(self.canvas,self.iface.cadDockWidget(),QgsMapToolCapture.CaptureNone);self.tool.setLayer(w.layers[role]);self.tool.digitizingCompleted.connect(self.captured);self.canvas.setMapTool(self.tool)
        self.status.setText('使用QGIS原生捕捉/高级数字化；左键绘制，线面右键完成，Esc取消。设备可连续放置。')

    def start_device(self):
        role=self.role.currentData();attrs={}
        if role=='BOITE':attrs['CAPACITE']=self.number(self.capacity)
        if role=='IMB':attrs['NB_LOC_TOT']=self.number(self.demand)
        self.start_capture(role,'device',dict(role=role,subtype=self.subtype.currentText(),attrs=attrs))

    def start_carrier(self):self.start_capture('INFRASTRUCTURE','carrier',dict(mode=self.mode.currentData(),start=self.start.currentData(),end=self.end.currentData()))
    def start_free_cable(self):self.start_capture('CABLE','free',dict(mode=self.mode.currentData(),capacity=self.number(self.capacity)))
    def start_zone(self):self.start_capture(self.zone.currentData(),'zone',dict(role=self.zone.currentData(),root=self.root.currentData()))
    def start_split(self):self.start_capture('PTECH','split',dict(uid=self.selected_uid()))

    def captured(self,feature):
        def execute():
            w=self.require();s=self._capture_spec;g=feature.geometry();kind=self._capture_kind
            if kind=='device':uid=w.place_device(s['role'],s['subtype'],g,attrs=s['attrs'])
            elif kind=='carrier':uid=w.draw_carrier(g,**s)
            elif kind=='zone':uid=w.draw_zone(s['role'],g,s['root'])
            elif kind=='split':uid=w.split_carrier(s['uid'],g)
            else:uid=w.add_object('CABLE',g,{'CAPACITE':s['capacity']},state=dict(mode=s['mode']))
            self.selected=uid;self.refresh();self.status.setText('已加入设计编辑；可继续绘制或Esc结束。尚未保存。')
        self.run(execute)

    def stop_tool(self):
        if self.tool:
            if self.canvas.mapTool() is self.tool:self.canvas.setMapTool(QgsMapToolPan(self.canvas))
            self.tool.deleteLater();self.tool=None

    def enable_snapping(self):
        w=self.require();config=QgsSnappingConfig(self.project.snappingConfig());config.setEnabled(True);config.setMode(QgsSnappingConfig.AdvancedConfiguration)
        for layer in w.layers.values():config.setIndividualLayerSettings(layer,QgsSnappingConfig.IndividualLayerSettings(True,Qgis.SnappingType.Vertex|Qgis.SnappingType.Segment,12,QgsTolerance.Pixels))
        self.project.setSnappingConfig(config);self.status.setText('已启用工作层捕捉；其他图层原有配置保留。吸附不等于工程接续。')

    def lay_cable(self):
        w=self.require();selected={str(f['fw_uuid']) for f in w.layers['INFRASTRUCTURE'].selectedFeatures()}
        for row in self.objects.selectionModel().selectedRows():
            uid=self.objects.item(row.row(),0).data(Qt.UserRole)
            if w.object(uid)[0]=='INFRASTRUCTURE':selected.add(uid)
        self.selected=w.draw_cable(self.start.currentData(),self.end.currentData(),list(selected),capacity=self.number(self.capacity),mode=self.mode.currentData());self.refresh()

    def bind_relation(self):
        data={'is_entry':self.rel_entry.isChecked()}
        if self.rel_units.text().strip():data['units']=int(self.rel_units.text())
        self.require().bind(self.rel_kind.currentData(),self.rel_source.currentData(),self.rel_target.currentData(),position=int(self.rel_pos.text()),data=data)

    def use_selected(self,combo):
        uid=self.selected_uid();index=combo.findData(uid)
        if index<0:
            role,f=self.require().object(uid);combo.addItem(role+' · '+str(f['CODE']),uid);index=combo.count()-1
        combo.setCurrentIndex(index)

    def refresh(self):
        self._loading=True
        try:
            enabled=bool(self.ws and not self.ws.closed);self.tabs.setEnabled(enabled)
            if not enabled:self.status.setText('未打开FTTH工作区');return
            self.location.setText(str(self.ws.directory));points=[];all_objects=[]
            for role,layer in self.ws.layers.items():
                for i,f in enumerate(layer.getFeatures()):
                    if i>=500:break
                    item=(role+' · '+str(f['CODE']),str(f['fw_uuid']));all_objects.append(item)
                    if role in DEVICES:points.append(item)
            for combo,items in [(self.start,points),(self.end,points),(self.root,[x for x in all_objects if x[0].startswith('SITE')]),(self.rel_source,all_objects),(self.rel_target,all_objects)]:
                old=combo.currentData();combo.blockSignals(True);combo.clear();combo.addItem('请选择',None)
                for text,uid in items:combo.addItem(text,uid)
                combo.setCurrentIndex(max(0,combo.findData(old)));combo.blockSignals(False)
            self.refresh_objects();self.status.setText(f'未保存图层 {len(self.ws.group.modifiedLayers())} · 可撤销工程操作 {self.ws.cursor} · 校验需基于当前编辑重新运行')
        finally:self._loading=False

    def refresh_objects(self,*_):
        if not self.ws:return
        term=self.search.text().strip().lower();self.objects.blockSignals(True);self.objects.setRowCount(0)
        for role,layer in self.ws.layers.items():
            for f in layer.getFeatures():
                if term and term not in (role+' '+str(f['CODE'])).lower():continue
                row=self.objects.rowCount()
                if row>=500:break
                self.objects.insertRow(row);uid=str(f['fw_uuid']);state=self.ws.state(uid)
                for col,value in enumerate((NAMES[role],str(f['CODE']),'锁定' if state.get('fixed') else state.get('subtype') or state.get('mode') or '草稿')):
                    item=QTableWidgetItem(value);item.setData(Qt.UserRole,uid);self.objects.setItem(row,col,item)
        self.objects.blockSignals(False)
        if self.selected:
            try:self.render_properties()
            except ValueError:self.selected=None

    def selection_changed(self):
        if self._loading:return
        rows=self.objects.selectionModel().selectedRows()
        if rows:self.selected=self.objects.item(rows[0].row(),0).data(Qt.UserRole);self.render_properties()

    def render_properties(self):
        role,f=self.require().object(self.selected);self.properties.setRowCount(0);self._property_values={}
        for name,definition in self.ws.schema[role].items():
            row=self.properties.rowCount();self.properties.insertRow(row);key=QTableWidgetItem(definition['description']+' · '+name);key.setData(Qt.UserRole,name);key.setFlags(key.flags()&~Qt.ItemIsEditable);self.properties.setItem(row,0,key);value=plain(f[name]);self.properties.setItem(row,1,QTableWidgetItem('' if value is None else str(value)));self._property_values[name]=value
        self.details.setPlainText(json.dumps(dict(uuid=self.selected,state=self.ws.state(self.selected),relations=[{n:plain(r[n]) for n in ('kind','source','target','position','data')} for r in self.ws.related(self.selected)]),ensure_ascii=False,indent=2,default=str))

    def apply_properties(self):
        uid=self.selected_uid();role,_=self.require().object(uid);values={}
        for row in range(self.properties.rowCount()):
            name=self.properties.item(row,0).data(Qt.UserRole);text=self.properties.item(row,1).text();kind=self.ws.schema[role][name]['type'];value=None if text=='' else int(text) if kind=='Integer' else float(text) if kind=='Double' else text
            if value!=self._property_values[name]:values[name]=value
        reason=''
        if 'LONGUEUR' in values:
            reason,ok=QInputDialog.getText(self,'声明长度','请输入手工声明长度的依据')
            if not ok:return
        self.ws.set_properties(uid,values,reason=reason)

    def native_tool(self,action):
        role,f=self.require().object(self.selected_uid());self.stop_tool();self.iface.setActiveLayer(self.ws.layers[role]);self.ws.layers[role].selectByIds([f.id()]);getattr(self.iface,action)().trigger()

    def remove_selection(self):
        uid=self.selected_uid();w=self.require();related=w.related(uid);detach=False
        if related:
            detach=QMessageBox.question(self,'关联影响',f'该对象有{len(related)}项关系。是否明确解除这些关系后删除？其余对象保留并待重新关联。',QMessageBox.Yes|QMessageBox.No,QMessageBox.No)==QMessageBox.Yes
            if not detach:return
        w.remove(uid,detach=detach);self.selected=None;self.refresh()

    def unlock(self):
        reason,ok=QInputDialog.getText(self,'设计副本解除锁定','原场勘不修改。请填写本副本变更点位的原因')
        if ok:self.require().unlock(self.selected_uid(),reason)

    def use_geometry(self):self.require().use_geometry_length(self.selected_uid())
    def undo(self):self.require().undo()
    def redo(self):self.require().redo()
    def save(self):
        self.stop_tool();issues=self.require().checks();path=self.require().save();self.refresh();self.save_guard.update();self.details.setPlainText(json.dumps(issues,ensure_ascii=False,indent=2));self.status.setText(f'已保存：{path}；另有{len(issues)}项设计检查提示，保存不表示正式交付通过。')
    def check_design(self):self.details.setPlainText(json.dumps(self.require().checks(),ensure_ascii=False,indent=2));self.tabs.setCurrentIndex(3)
    def export(self,strict):
        folder=QFileDialog.getExistingDirectory(self,'选择导出父目录')
        if folder:self.require().export_package(Path(folder)/('FTTH_'+datetime.now().strftime('%Y%m%d_%H%M%S_%f')),strict=strict)
    def locate(self):
        role,f=self.require().object(self.selected_uid());layer=self.ws.layers[role];self.iface.setActiveLayer(layer);layer.selectByIds([f.id()]);self.canvas.zoomToSelected(layer)
    def clear_selection(self):
        if self.ws:
            for layer in self.ws.layers.values():layer.removeSelection()
        self.selected=None;self.objects.clearSelection();self.properties.setRowCount(0)
