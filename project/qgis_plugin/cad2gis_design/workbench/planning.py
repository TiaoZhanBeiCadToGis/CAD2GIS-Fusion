"""Live topology, demand scenarios and iterative completion in QGIS Desktop."""
import json
from pathlib import Path

from qgis.PyQt import sip
from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QFormLayout,QLabel,
    QComboBox,QDoubleSpinBox,QSpinBox,QPushButton,QTableWidget,QTableWidgetItem,
    QAbstractItemView,QPlainTextEdit,QProgressBar,QGroupBox,QCheckBox,QScrollArea)
from qgis.core import QgsApplication,QgsTask,QgsMapLayerProxyModel
from qgis.gui import QgsMapLayerComboBox

from cad2gis.design.live_network import build_network,plan_completion,plan_growth
from .editing import working_layers
from .network import capture,publish,fork_scenario,analysis_group


class NetworkPlanner(QWidget):
    analysisReady = pyqtSignal(object, object)
    analysisInvalidated = pyqtSignal()

    def __init__(self,workbench):
        super().__init__()
        self.wb=workbench; self.project=workbench.project
        self.task=None; self.snapshot=None; self.result=None; self.closed=False
        self.last_directory=None; self.last_error=''
        layout=QVBoxLayout(self)
        self.mode=QComboBox()
        for name,key in [('Network model · 网络建模','TOPOLOGY'),('Capacity planning · 容量规划','GROWTH'),('Access design · 接入设计','COMPLETION')]:
            self.mode.addItem(name,key)
        layout.addWidget(self.mode)
        self.hint=QLabel('读取当前 Working 图层；支持编辑缓冲区预览。场景另存为新版本。')
        self.hint.setWordWrap(True); layout.addWidget(self.hint)
        self.evidence_drop = QPushButton('源证据约束住户接入…')
        self.evidence_drop.setToolTip('从冻结转换成果生成独立候选包；可选复用优先或总路径最短，保留服务归属与端口门禁。')
        self.evidence_drop.clicked.connect(self.open_evidence_drop)
        self.evidence_drop.setEnabled(callable(getattr(self.wb, 'premise_design_callback', None)))
        layout.addWidget(self.evidence_drop)
        self.parameter_scroll=QScrollArea(); self.parameter_scroll.setWidgetResizable(True)
        self.parameter_scroll.setMinimumHeight(185); self.parameter_scroll.setMaximumHeight(330)
        parameter_body=QWidget(); parameters=QVBoxLayout(parameter_body)
        parameters.setContentsMargins(0,0,5,0)
        settings=QGroupBox('Network parameters'); self.settings=settings; form=QFormLayout(settings)
        self.root=QComboBox(); form.addRow('Root SITE',self.root)
        self.tolerance=QDoubleSpinBox(); self.tolerance.setRange(0,10); self.tolerance.setDecimals(3); self.tolerance.setValue(.5); self.tolerance.setSuffix(' m')
        self.tolerance.setToolTip('端点与设施的匹配容差；有多个候选或引用冲突时保持未连接，不移动源几何。')
        form.addRow('Contact tolerance',self.tolerance)
        self.scope=QComboBox(); self.scope.addItem('All IMB','ALL'); self.scope.addItem('Selected IMB','SELECTED')
        form.addRow('Scope',self.scope)
        self.roads=QgsMapLayerComboBox(); self.roads.setFilters(QgsMapLayerProxyModel.LineLayer); self.roads.setAllowEmptyLayer(True); self.roads.setLayer(None)
        self.roads.setToolTip('可选道路规划上下文；自动读取 INFRASTRUCTURE，无需重复选择。')
        form.addRow('Road context (optional)',self.roads)
        parameters.addWidget(settings)
        self.growth_box=QGroupBox('Demand model · scenario assumptions'); gf=QFormLayout(self.growth_box)
        self.percent=QSpinBox(); self.percent.setRange(0,500); self.percent.setValue(100); self.percent.setSuffix(' %')
        self.fallback=QSpinBox(); self.fallback.setRange(0,100000); self.fallback.setSpecialValueText('Unknown'); self.fallback.setToolTip('仅对 NB_LOC_TOT 为空的楼宇使用；显式场景假设，不是从 CAD 提取的真实户数。')
        self.reserve=QDoubleSpinBox(); self.reserve.setRange(1,3); self.reserve.setValue(1.15); self.reserve.setSingleStep(.05)
        self.ratio=QSpinBox(); self.ratio.setRange(1,128); self.ratio.setValue(1); self.ratio.setToolTip('承载光缆的户数/芯规划比；箱体按每户一端口估算。参数不代表已完成逐纤分配。')
        for title,widget in [('Growth',self.percent),('Unknown IMB households',self.fallback),('Reserve factor',self.reserve),('Users / upstream fibre',self.ratio)]: gf.addRow(title,widget)
        parameters.addWidget(self.growth_box)
        self.completion_box=QGroupBox('Routing limits'); cf=QFormLayout(self.completion_box)
        self.access=QDoubleSpinBox(); self.access.setRange(0,500); self.access.setValue(25); self.access.setSuffix(' m')
        self.maximum=QDoubleSpinBox(); self.maximum.setRange(1,50000); self.maximum.setValue(1000); self.maximum.setSuffix(' m')
        cf.addRow('Max access connector',self.access); cf.addRow('Max route length',self.maximum)
        label=QLabel('只沿 INFRASTRUCTURE / 指定道路生成候选；接入段为新设计。已有服务关系但上游断开的 IMB 保留为问题。')
        label.setWordWrap(True); cf.addRow(label); parameters.addWidget(self.completion_box)
        self.parameter_scroll.setWidget(parameter_body); layout.addWidget(self.parameter_scroll)
        buttons=QHBoxLayout(); self.run=QPushButton('校验网络连接'); self.cancel=QPushButton('取消'); self.cancel.setEnabled(False)
        self.run.setProperty('role', 'primary')
        buttons.addWidget(self.run); buttons.addWidget(self.cancel); layout.addLayout(buttons)
        self.progress=QProgressBar(); self.progress.hide(); layout.addWidget(self.progress)
        self.summary=QLabel('尚未分析'); self.summary.setWordWrap(True); layout.addWidget(self.summary)
        self.table=QTableWidget(0,4); self.table.setHorizontalHeaderLabels(['Apply','Object','Type','Result / reason'])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows); self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True); self.table.setColumnWidth(0,45); self.table.setColumnWidth(1,135); self.table.setColumnWidth(2,125)
        self.table.setMinimumHeight(130); layout.addWidget(self.table,1)
        row=QHBoxLayout(); self.all=QCheckBox('全选候选'); self.locate=QPushButton('定位'); self.apply=QPushButton('生成新场景')
        row.addWidget(self.all); row.addWidget(self.locate); row.addWidget(self.apply); layout.addLayout(row)
        self.details=QPlainTextEdit(); self.details.setReadOnly(True); self.details.setMaximumHeight(115); layout.addWidget(self.details)
        self.history=QComboBox(); self.history.setToolTip('当前场景及可回退父版本的保存路径'); layout.addWidget(self.history)
        self.run.clicked.connect(self.analyze); self.cancel.clicked.connect(self.cancel_task); self.apply.clicked.connect(self.apply_selected)
        self.locate.clicked.connect(self.locate_selected); self.all.toggled.connect(self.check_all)
        self.mode.currentIndexChanged.connect(self.mode_changed); self.table.itemSelectionChanged.connect(self.describe)
        for widget in (self.tolerance,self.percent,self.fallback,self.reserve,self.ratio,self.access,self.maximum):
            widget.valueChanged.connect(self.parameters_changed)
        self.root.currentIndexChanged.connect(self.parameters_changed)
        self.scope.currentIndexChanged.connect(self.parameters_changed)
        self.roads.layerChanged.connect(self.parameters_changed)
        self.mode_changed()

    def parameters_changed(self,*_):
        if self.result:
            self.analysisInvalidated.emit()
            self.apply.setEnabled(False)
            self.summary.setText('参数已变化，请重新分析后生成场景。')

    def open_evidence_drop(self):
        callback = getattr(self.wb, 'premise_design_callback', None)
        if callable(callback):
            callback()

    def set_running(self,running):
        for widget in (self.settings,self.growth_box,self.completion_box,self.mode):
            widget.setEnabled(not running)
        self.run.setEnabled(not running); self.cancel.setEnabled(running)

    def mode_changed(self,*_):
        self.analysisInvalidated.emit()
        kind=self.mode.currentData()
        self.growth_box.setVisible(kind=='GROWTH'); self.completion_box.setVisible(kind=='COMPLETION')
        self.run.setText('校验网络连接' if kind=='TOPOLOGY' else '评估需求与容量' if kind=='GROWTH' else '诊断接入缺口')
        self.apply.setEnabled(False); self.result=None; self.table.setRowCount(0)
        self.summary.setText('参数调整后请重新分析。')

    def show_mode(self,kind):
        if self.task is not None:
            self.wb.show_page(3)
            return
        self.mode.setCurrentIndex(self.mode.findData(kind))
        self.wb.show_page(3)

    def refresh(self):
        roles=working_layers(self.project)
        current=self.root.currentData(); self.root.blockSignals(True); self.root.clear(); self.root.addItem('All SITE roots','')
        if 'SITE' in roles:
            for f in roles['SITE'].getFeatures(): self.root.addItem(str(f['CODE']),str(f['fw_uuid']))
        self.root.setCurrentIndex(max(0,self.root.findData(current))); self.root.blockSignals(False)
        self.run.setEnabled(bool(roles) and self.task is None)
        self.history.clear()
        if roles:
            directory=Path(next(iter(roles.values())).customProperty('fiberweave/workspace'))
            try:
                metadata=json.loads((directory/'workspace.json').read_text(encoding='utf-8'))
                self.history.addItem('Current: '+self.project.fileName(),self.project.fileName())
                if metadata.get('parent_project'): self.history.addItem('Parent: '+metadata['parent_project'],metadata['parent_project'])
            except (OSError,ValueError): pass
        if self.result and self.snapshot:
            try:
                if capture(self.project,self.roads.currentLayer())['fingerprint']!=self.snapshot['fingerprint']:
                    self.apply.setEnabled(False); self.summary.setText('STALE · 工作层已变化，请重新分析。')
                    group=analysis_group(self.project)
                    if group:
                        for node in group.findLayers():
                            if node.layer() and node.layer().customProperty('fiberweave/result',''):
                                node.setItemVisibilityChecked(False)
            except (ValueError,OSError,RuntimeError): self.apply.setEnabled(False)

    def options(self):
        selection=[]
        if self.scope.currentData()=='SELECTED':
            layer=working_layers(self.project).get('IMB')
            selection=sorted(str(f['fw_uuid']) for f in layer.selectedFeatures()) if layer else []
            if not selection: raise ValueError('请选择 Working / IMB 中的楼宇，或将 Scope 改为 All IMB。')
        return {'tolerance_m':self.tolerance.value(),'root_id':self.root.currentData(),
                'selected':selection,'percent':self.percent.value(),'fallback_demand':self.fallback.value(),
                'reserve':self.reserve.value(),'users_per_fibre':self.ratio.value(),
                'access_m':self.access.value(),'max_route_m':self.maximum.value()}

    def analyze(self):
        if self.task is not None: return
        if getattr(self.wb,'publication',None) and self.wb.publication.task is not None:
            self.fail(ValueError('交付校核运行中，请完成或取消后继续。')); return
        if getattr(self.wb,'operations',None) and self.wb.operations.task is not None:
            self.fail(ValueError('已有工程分析运行中，请完成或取消后继续。')); return
        try:
            self.wb.editor.stop_tools()
            snapshot=capture(self.project,self.roads.currentLayer()); options=self.options(); kind=self.mode.currentData()
        except Exception as error:
            self.fail(error); return
        self.result=None; self.apply.setEnabled(False); self.last_error=''; self.table.setRowCount(0)
        self.analysisInvalidated.emit()
        self.progress.setRange(0,0); self.progress.show(); self.set_running(True)
        self.summary.setText('正在读取当前图元并计算…'+('（包含未保存的编辑）' if snapshot['unsaved'] else ''))
        def work(task):
            operation={'TOPOLOGY':build_network,'GROWTH':plan_growth,'COMPLETION':plan_completion}[kind]
            if task.isCanceled(): return None
            result=operation(snapshot,options)
            return None if task.isCanceled() else result
        def done(error,result=None):
            if self.closed or sip.isdeleted(self): return
            self.task=None; self.progress.hide(); self.set_running(False)
            if error:
                self.fail(error); return
            if result is None:
                self.summary.setText('已取消，未修改工作层。'); return
            try:
                if capture(self.project,self.roads.currentLayer())['fingerprint']!=snapshot['fingerprint']:
                    raise ValueError('计算期间工作层已变化，结果未加载；请重新分析。')
                if options!=self.options():
                    raise ValueError('计算期间参数或选择范围已变化，请重新分析。')
                result['options']=options
                self.last_directory=publish(self.project,snapshot,result,kind)
                self.snapshot=snapshot; self.result=result; self.fill(kind)
                self.analysisReady.emit(snapshot, result)
            except Exception as exc: self.fail(exc)
        self.task=QgsTask.fromFunction('FiberWeave '+kind,work,on_finished=done)
        QgsApplication.taskManager().addTask(self.task)

    def fill(self,kind):
        result=self.result; candidates=result.get('candidates',[])
        rows=(result['issues'] if kind=='TOPOLOGY' else candidates+result['unresolved'])
        self.table.setRowCount(len(rows))
        for index,row in enumerate(rows):
            item=QTableWidgetItem(); item.setData(Qt.UserRole,row)
            item.setFlags(item.flags() & ~Qt.ItemIsUserCheckable)
            if row in candidates:
                item.setFlags(item.flags()|Qt.ItemIsUserCheckable); item.setCheckState(Qt.Unchecked)
            self.table.setItem(index,0,item)
            for col,text in enumerate((row.get('code',row.get('object_id','')),row.get('kind','UNRESOLVED'),row.get('detail',row.get('reason',''))),1):
                self.table.setItem(index,col,QTableWidgetItem(str(text)))
        summary=result.get('summary',result.get('baseline',{}))
        text=f"IMB {summary.get('connected_premises',0)} / {summary.get('premises',0)} connected · {summary.get('components',0)} components"
        if kind!='TOPOLOGY': text+=f"\n{len(candidates)} candidates · {len(result['unresolved'])} unresolved"
        else: text+=f"\n{len(result['edges'])} links · {len(result['issues'])} issues"
        self.summary.setText(text)
        self.details.setPlainText('保存位置：'+str(self.last_directory)+'\n'+
            ('SERVICE 为逻辑服务关系，不代表已铺设入户光缆。' if kind=='TOPOLOGY' else '勾选候选后生成新场景，原工作层保持为父版本。容量参数是规划假设，不是标准校审结论。'))
        self.all.blockSignals(True); self.all.setChecked(False); self.all.blockSignals(False)
        self.apply.setEnabled(bool(candidates))

    def check_all(self,checked):
        for row in range(self.table.rowCount()):
            item=self.table.item(row,0)
            if item.flags() & Qt.ItemIsUserCheckable: item.setCheckState(Qt.Checked if checked else Qt.Unchecked)

    def apply_selected(self):
        if not self.result: return
        ids=[self.table.item(r,0).data(Qt.UserRole)['id'] for r in range(self.table.rowCount())
             if self.table.item(r,0).checkState()==Qt.Checked]
        try:
            if self.options()!=self.result['options']:
                raise ValueError('参数或选择范围已变化，请重新分析。')
            self.wb.editor.stop_tools()
            path=fork_scenario(self.project,self.snapshot,self.result,ids,self.roads.currentLayer())
            self.result=None; self.apply.setEnabled(False); self.table.setRowCount(0)
            self.wb.refresh(); self.summary.setText('场景已保存：'+str(path)+'\n再次运行拓扑生成或补全，可检查本轮效果并继续迭代。')
            self.wb.iface.messageBar().pushSuccess('FiberWeave','新场景已加载；父版本可从工程文件重新打开。')
        except Exception as error: self.fail(error)

    def describe(self):
        row=self.table.currentRow()
        if row>=0 and self.table.item(row,0):
            data=self.table.item(row,0).data(Qt.UserRole)
            self.details.setPlainText(json.dumps({k:v for k,v in data.items() if k not in ('geometry','additions','updates')},ensure_ascii=False,indent=2))

    def locate_selected(self):
        row=self.table.currentRow()
        if row<0 or not self.table.item(row,0): return
        data=self.table.item(row,0).data(Qt.UserRole); identity=data.get('object_id')
        if identity in self.wb.records:
            self.wb._select([identity]); self.wb.layers.zoom([identity])

    def fail(self,error):
        self.last_error=str(error); self.summary.setText(str(error)); self.apply.setEnabled(False)
        self.wb.iface.messageBar().pushWarning('FiberWeave',str(error))

    def cancel_task(self):
        if self.task: self.task.cancel()

    def dispose(self):
        self.closed=True; self.cancel_task()
