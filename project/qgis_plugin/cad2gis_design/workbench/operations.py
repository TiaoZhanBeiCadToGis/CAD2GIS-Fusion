"""Current-working-layer tracing, quantities and failure/protection scenarios."""
from copy import deepcopy
import csv
import json
from pathlib import Path

from qgis.PyQt import sip
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QFormLayout,QLabel,
    QComboBox,QDoubleSpinBox,QSpinBox,QPushButton,QTableWidget,QTableWidgetItem,
    QAbstractItemView,QPlainTextEdit,QProgressBar,QGroupBox,QCheckBox,QFileDialog,
    QScrollArea)
from qgis.core import QgsApplication,QgsTask,QgsMapLayerProxyModel
from qgis.gui import QgsMapLayerComboBox

from cad2gis.design.live_operations import trace_network,plan_reliability
from cad2gis.design.live_quantities import calculate_quantities
from cad2gis.design.live_network import fingerprint
from .editing import working_layers
from .network import capture,publish,fork_scenario,analysis_group


def _csv_cell(value):
    if isinstance(value,(list,dict,tuple)):
        value=json.dumps(value,ensure_ascii=False,sort_keys=True)
    if isinstance(value,str) and value.lstrip().startswith(('=','+','-','@')):
        return "'"+value
    return value


def write_result_csv(path,result):
    rows=result.get('rows',[])+[dict(r,kind='UNRESOLVED',detail=r.get('reason','')) for r in result.get('unresolved',[])]
    preferred=['id','object_id','code','kind','item_code','specification','category','quantity_type',
               'quantity','unit','status','unit_price','amount','currency','detail','basis','snapshot_fingerprint']
    keys=sorted(set().union(*(r.keys() for r in rows)) - set(preferred) - {'geometry','additions','updates'}) if rows else []
    with Path(path).open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=preferred+keys,extrasaction='ignore'); writer.writeheader()
        for row in rows:
            row=dict(row,snapshot_fingerprint=result['fingerprint'])
            writer.writerow({k:_csv_cell(v) for k,v in row.items()})


class NetworkOperations(QWidget):
    def __init__(self,workbench):
        super().__init__(); self.wb=workbench; self.project=workbench.project
        self.task=None; self.closed=False; self.result=None; self.snapshot=None
        self.last_error=''; self.last_directory=None; self.catalogue=[]; self.baseline=None
        self.workspace=None; self.display_rows=[]
        layout=QVBoxLayout(self)
        self.mode=QComboBox()
        for text,key in [('Service paths · 业务路径','TRACE'),('Resource schedule · 资源核算','QUANTITIES'),('Resilience assessment · 韧性评估','RELIABILITY')]:
            self.mode.addItem(text,key)
        layout.addWidget(self.mode)
        scroll=QScrollArea(); scroll.setWidgetResizable(True); scroll.setMinimumHeight(165); scroll.setMaximumHeight(260)
        self.settings=QWidget(); settings=QVBoxLayout(self.settings); settings.setContentsMargins(0,0,5,0)
        self.object_box=QGroupBox('Network object'); form=QFormLayout(self.object_box)
        self.object=QComboBox(); self.object.setEditable(True); self.object.setInsertPolicy(QComboBox.NoInsert)
        form.addRow('Object / CODE',self.object)
        self.use_selection=QPushButton('使用地图所选对象'); form.addRow(self.use_selection)
        self.direction=QComboBox()
        for name,key in [('Upstream','UPSTREAM'),('Downstream','DOWNSTREAM'),('Both','BOTH')]: self.direction.addItem(name,key)
        form.addRow('Trace direction',self.direction); settings.addWidget(self.object_box)
        self.quantity_box=QGroupBox('Measurement rules'); form=QFormLayout(self.quantity_box)
        self.scope=QComboBox()
        for name,key in [('Inventory · 存量清单','ALL'),('Planned · 计划工程','PLANNED'),('Delta · 相对父版本','DELTA')]: self.scope.addItem(name,key)
        form.addRow('Scope',self.scope)
        self.selected=QCheckBox('仅统计地图选中的工作对象'); form.addRow(self.selected)
        self.slack=QDoubleSpinBox(); self.slack.setRange(0,100); self.slack.setSuffix(' %')
        self.end_reserve=QDoubleSpinBox(); self.end_reserve.setRange(0,1000); self.end_reserve.setSuffix(' m / end')
        form.addRow('Cable allowance',self.slack); form.addRow('End reserve',self.end_reserve)
        self.baseline_label=QLabel('Parent snapshot: unavailable'); self.baseline_label.setWordWrap(True)
        self.baseline_button=QPushButton('选择基线快照'); form.addRow(self.baseline_label,self.baseline_button)
        row=QHBoxLayout(); self.rates_load=QPushButton('导入单价 CSV'); self.rates_template=QPushButton('导出单价模板')
        self.rates_clear=QPushButton('清除单价')
        row.addWidget(self.rates_load); row.addWidget(self.rates_template); row.addWidget(self.rates_clear); form.addRow(row)
        self.rates_label=QLabel('Rates: none · 不推测市场价格'); form.addRow(self.rates_label)
        settings.addWidget(self.quantity_box)
        self.reliability_box=QGroupBox('Failure scenario'); form=QFormLayout(self.reliability_box)
        self.failure_mode=QComboBox()
        for name,key in [('Object outage','OBJECT'),('Carrier outage','CARRIER'),('Shared risk group','SRLG')]: self.failure_mode.addItem(name,key)
        self.critical=QSpinBox(); self.critical.setRange(1,1000000); self.critical.setValue(1)
        self.propose=QCheckBox('生成绕行保护候选并复测同一故障')
        self.access=QDoubleSpinBox(); self.access.setRange(0,500); self.access.setValue(25); self.access.setSuffix(' m')
        self.maximum=QDoubleSpinBox(); self.maximum.setRange(1,50000); self.maximum.setValue(2000); self.maximum.setSuffix(' m')
        self.roads=QgsMapLayerComboBox(); self.roads.setFilters(QgsMapLayerProxyModel.LineLayer); self.roads.setAllowEmptyLayer(True); self.roads.setLayer(None)
        for label,widget in [('Failure model',self.failure_mode),('Critical IMB threshold',self.critical),('Max access connector',self.access),('Max bypass length',self.maximum),('Road context',self.roads)]: form.addRow(label,widget)
        form.addRow(self.propose)
        self.limit=QLabel('保护结果表示指定故障下的图连通恢复；纤芯、端口、熔接、供电和共同风险仍需验证。')
        self.limit.setWordWrap(True); form.addRow(self.limit); settings.addWidget(self.reliability_box)
        scroll.setWidget(self.settings); layout.addWidget(scroll)
        row=QHBoxLayout(); self.run=QPushButton('开始追踪'); self.cancel=QPushButton('取消'); self.cancel.setEnabled(False)
        self.run.setProperty('role', 'primary')
        row.addWidget(self.run); row.addWidget(self.cancel); layout.addLayout(row)
        self.progress=QProgressBar(); self.progress.hide(); layout.addWidget(self.progress)
        self.summary=QLabel('选择工作层对象开始。'); self.summary.setWordWrap(True); layout.addWidget(self.summary)
        self.view=QComboBox()
        for label,key in [('Items / issues','ITEMS'),('Cable loading · 承载用户','CABLE_LOAD'),('Carrier usage · 共路占用','CARRIER_USE'),('Grouped schedule · 汇总清单','GROUPS')]: self.view.addItem(label,key)
        layout.addWidget(self.view)
        self.table=QTableWidget(0,5); self.table.setHorizontalHeaderLabels(['选','对象 / 项目','类型','数量 / 影响','结果 / 依据'])
        self.table.setMinimumHeight(150)
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows); self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True); self.table.setColumnWidth(0,42); self.table.setColumnWidth(1,150)
        self.table.setColumnWidth(2,110); self.table.setColumnWidth(3,110); layout.addWidget(self.table,1)
        row=QHBoxLayout(); self.locate=QPushButton('定位所选'); self.highlight=QPushButton('高亮结果'); self.export=QPushButton('导出 CSV')
        for w in (self.locate,self.highlight,self.export): row.addWidget(w)
        layout.addLayout(row)
        self.apply=QPushButton('接受所选保护候选 · 生成新场景'); self.apply.setEnabled(False); layout.addWidget(self.apply)
        self.details=QPlainTextEdit(); self.details.setReadOnly(True); self.details.setMaximumHeight(95); layout.addWidget(self.details)
        self.mode.currentIndexChanged.connect(self.mode_changed); self.run.clicked.connect(self.analyze)
        self.cancel.clicked.connect(self.cancel_task); self.use_selection.clicked.connect(self.from_map)
        self.locate.clicked.connect(self.locate_selected); self.highlight.clicked.connect(self.highlight_result)
        self.table.itemSelectionChanged.connect(self.describe); self.export.clicked.connect(self.export_csv)
        self.view.currentIndexChanged.connect(lambda *_:self.fill() if self.result else None)
        self.apply.clicked.connect(self.apply_selected); self.rates_load.clicked.connect(self.load_rates)
        self.rates_clear.clicked.connect(self.clear_rates)
        self.rates_template.clicked.connect(self.export_rates_template); self.baseline_button.clicked.connect(self.load_baseline)
        for w in (self.object,self.direction,self.scope,self.failure_mode): w.currentIndexChanged.connect(self.changed)
        self.object.editTextChanged.connect(self.changed)
        for w in (self.slack,self.end_reserve,self.critical,self.access,self.maximum): w.valueChanged.connect(self.changed)
        for w in (self.selected,self.propose): w.toggled.connect(self.changed)
        self.roads.layerChanged.connect(self.changed); self.mode_changed()

    def changed(self,*_):
        if self.result:
            self.apply.setEnabled(False); self.export.setEnabled(False)
            self.summary.setText('参数已变化，请重新计算。')

    def mode_changed(self,*_):
        kind=self.mode.currentData(); self.object_box.setVisible(kind!='QUANTITIES')
        self.direction.setVisible(kind=='TRACE'); self.quantity_box.setVisible(kind=='QUANTITIES')
        self.reliability_box.setVisible(kind=='RELIABILITY'); self.apply.setVisible(kind=='RELIABILITY')
        self.table.setColumnHidden(0,kind!='RELIABILITY')
        self.view.setVisible(kind=='QUANTITIES'); self.view.blockSignals(True); self.view.setCurrentIndex(0); self.view.blockSignals(False)
        self.run.setText({'TRACE':'追踪当前网络','QUANTITIES':'核算工程量','RELIABILITY':'分析故障与保护'}[kind])
        self.result=None; self.table.setRowCount(0); self.apply.setEnabled(False); self.export.setEnabled(False)
        self.rates_template.setEnabled(False); self.summary.setText('读取当前工作层；调整参数后运行。')

    def show_mode(self,kind):
        if self.task is None: self.mode.setCurrentIndex(self.mode.findData(kind))
        self.wb.show_page(4)

    def from_map(self):
        ids=self.selection_ids()
        if len(ids)!=1: self.fail(ValueError('请在 Working 图层选择一个对象。')); return
        index=self.object.findData(ids[0])
        if index<0: self.fail(ValueError('请选择 SITE / BOITE / IMB / CABLE / INFRASTRUCTURE。')); return
        self.object.setCurrentIndex(index)

    def selection_ids(self):
        return sorted({str(f['fw_uuid']) for layer in working_layers(self.project).values() for f in layer.selectedFeatures()})

    def refresh(self):
        layers=working_layers(self.project); current=self.object.currentData()
        self.object.blockSignals(True); self.object.clear(); self.object.addItem('Auto · highest-impact cable','')
        for role in ('SITE','BOITE','IMB','CABLE','INFRASTRUCTURE'):
            if role in layers:
                for feature in layers[role].getFeatures():
                    self.object.addItem(role+' · '+str(feature['CODE']),str(feature['fw_uuid']))
        self.object.setCurrentIndex(max(0,self.object.findData(current))); self.object.blockSignals(False)
        self.run.setEnabled(bool(layers) and self.task is None)
        workspace=str(next(iter(layers.values())).customProperty('fiberweave/workspace')) if layers else None
        if workspace!=self.workspace:
            self.workspace=workspace; self.baseline=None
            path=Path(workspace)/'input.json' if workspace else None
            if path and path.is_file():
                try: self.baseline=json.loads(path.read_text(encoding='utf-8')); fingerprint(self.baseline)
                except (OSError,ValueError,KeyError): self.baseline=None
            self.baseline_label.setText('Parent snapshot: '+('available' if self.baseline else 'unavailable'))
        if self.result:
            try: self.ensure_current()
            except Exception:
                self.apply.setEnabled(False); self.export.setEnabled(False); self.summary.setText('STALE · 工作层已变化，请重新计算。')
                group=analysis_group(self.project)
                if group:
                    for node in group.findLayers():
                        if node.layer() and node.layer().customProperty('fiberweave/result','')==self.result['kind']: node.setItemVisibilityChecked(False)

    def options(self):
        kind=self.mode.currentData(); identity=self.object.currentData()
        if kind!='QUANTITIES' and self.object.currentText()!=self.object.itemText(self.object.currentIndex()):
            raise ValueError('请从匹配列表选择一个有效 CODE。')
        options={'tolerance_m':.5}
        if kind=='TRACE':
            if not identity: raise ValueError('请在地图选择对象，或从 Object 列表选择追踪起点。')
            options.update(start_id=identity,direction=self.direction.currentData())
        elif kind=='QUANTITIES':
            selected=self.selection_ids() if self.selected.isChecked() else []
            if self.selected.isChecked() and not selected: raise ValueError('尚未选择工作对象。')
            options.update(scope=self.scope.currentData(),selected_ids=selected,slack_percent=self.slack.value(),end_reserve_m=self.end_reserve.value(),catalogue=deepcopy(self.catalogue))
        else:
            options.update(failure_id=identity,failure_mode=self.failure_mode.currentData(),critical_min_premises=self.critical.value(),propose=self.propose.isChecked(),access_m=self.access.value(),max_route_m=self.maximum.value())
        return options

    def road_layer(self):
        return self.roads.currentLayer() if self.mode.currentData()=='RELIABILITY' else None

    def ensure_current(self):
        if not self.result or capture(self.project,self.road_layer())['fingerprint']!=self.snapshot['fingerprint']:
            raise ValueError('工作层已变化，请重新计算后再操作。')
        if self.options()!=self.result['request_options']: raise ValueError('参数或选择范围已变化，请重新计算。')
        if self.result['kind']=='QUANTITIES' and self.scope.currentData()=='DELTA':
            if not self.baseline or fingerprint(self.baseline)!=self.result.get('baseline_fingerprint'):
                raise ValueError('基线已变化，请重新核算。')

    def analyze(self):
        if getattr(self.wb,'publication',None) and self.wb.publication.task is not None:
            self.fail(ValueError('交付校核运行中，请完成或取消后继续。')); return
        if self.task is not None or self.wb.planner.task is not None:
            self.fail(ValueError('已有网络计算运行中，请完成或取消后继续。')); return
        try:
            self.wb.editor.stop_tools(); snapshot=capture(self.project,self.road_layer())
            options=self.options(); baseline=deepcopy(self.baseline); kind=self.mode.currentData()
        except Exception as error: self.fail(error); return
        self.result=None; self.last_error=''; self.table.setRowCount(0); self.apply.setEnabled(False); self.export.setEnabled(False)
        self.settings.setEnabled(False); self.mode.setEnabled(False); self.run.setEnabled(False); self.cancel.setEnabled(True)
        self.progress.setRange(0,0); self.progress.show(); self.summary.setText('正在计算当前工作层…')
        def work(task):
            if task.isCanceled(): return None
            result=(trace_network(snapshot,options) if kind=='TRACE' else calculate_quantities(snapshot,options,baseline)
                    if kind=='QUANTITIES' else plan_reliability(snapshot,options))
            return None if task.isCanceled() else result
        def done(error,result=None):
            if self.closed or sip.isdeleted(self): return
            self.task=None; self.settings.setEnabled(True); self.mode.setEnabled(True); self.run.setEnabled(True)
            self.cancel.setEnabled(False); self.progress.hide()
            if error: self.fail(error); return
            if result is None: self.summary.setText('已取消。'); return
            try:
                if capture(self.project,self.road_layer())['fingerprint']!=snapshot['fingerprint'] or options!=self.options():
                    raise ValueError('计算期间输入或参数已变化，结果未加载。')
                result['request_options']=options
                self.last_directory=publish(self.project,snapshot,result,kind)
                if kind=='QUANTITIES' and options['scope']=='DELTA' and baseline:
                    (self.last_directory/'baseline.json').write_text(json.dumps(baseline,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
                write_result_csv(self.last_directory/'items.csv',result)
                if kind=='QUANTITIES':
                    for name,records in [('cable-loading',result.get('cable_utilisation',[])),('carrier-usage',result.get('carrier_utilisation',[])),('grouped-schedule',result['summary'].get('item_groups',[]))]:
                        write_result_csv(self.last_directory/(name+'.csv'),dict(result,rows=records,unresolved=[]))
                self.snapshot=snapshot; self.result=result; self.fill()
            except Exception as exc: self.fail(exc)
        self.task=QgsTask.fromFunction('FiberWeave '+kind,work,on_finished=done); QgsApplication.taskManager().addTask(self.task)

    def fill(self):
        r=self.result; s=r['summary']; kind=r['kind']; candidates=r.get('candidates',[])
        candidate_ids={c['id'] for c in candidates}
        rows=candidates+[x for x in r.get('rows',[]) if x.get('id') not in candidate_ids]+[dict(x,kind='UNRESOLVED',detail=x.get('reason','')) for x in r.get('unresolved',[])]
        if kind=='QUANTITIES' and self.view.currentData()!='ITEMS':
            key=self.view.currentData()
            if key=='CABLE_LOAD':
                rows=[dict(x,kind='CABLE_LOAD',detail=f"{x.get('connected_premises',0)} IMB; fibres {x.get('used_fibres')} / {x.get('capacity_fibres')}; declared use only") for x in r.get('cable_utilisation',[])]
            elif key=='CARRIER_USE':
                rows=[dict(x,kind='CARRIER_USE',detail=f"{x.get('cable_count',0)} associated cables; shared physical resource") for x in r.get('carrier_utilisation',[])]
            else:
                rows=[dict(x,kind=x.get('category','GROUP'),detail=x.get('specification') or 'UNKNOWN SPECIFICATION') for x in s.get('item_groups',[])]
        self.display_rows=rows; self.table.setRowCount(len(rows))
        for index,row in enumerate(rows):
            item=QTableWidgetItem(); item.setData(Qt.UserRole,row); item.setFlags(item.flags() & ~Qt.ItemIsUserCheckable)
            if row in candidates: item.setFlags(item.flags()|Qt.ItemIsUserCheckable); item.setCheckState(Qt.Unchecked)
            self.table.setItem(index,0,item)
            amount=row.get('quantity'); quantity_text=f'{amount:g}' if isinstance(amount,(int,float)) else 'Unknown'
            impact=(f"{quantity_text} {row.get('unit','')}" if 'quantity' in row else
                    f"{row.get('restored_premises')} IMB restored" if 'restored_premises' in row else
                    f"{row.get('lost_premises')} IMB lost" if 'lost_premises' in row else '')
            for col,text in enumerate((row.get('code') or row.get('item_code') or row.get('object_id',''),row.get('kind',''),impact,row.get('detail','')),1):
                self.table.setItem(index,col,QTableWidgetItem(str(text)))
        if kind=='TRACE':
            text=f"{s.get('premises',0)} IMB · {s.get('known_households',0)} known households · {s.get('unknown_household_premises',0)} unknown\n{s.get('cable_count',0)} cables · {s.get('cable_length_m',0):.2f} m · SERVICE = logical"
        elif kind=='QUANTITIES':
            text=f"Cable {s.get('cable_installation_length_m',0):.2f} m · procurement {s.get('cable_procurement_length_m',0):.2f} m\nInfrastructure {s.get('infrastructure_length_m',0):.2f} m · {s.get('unpriced_row_count',0)} unpriced rows"
            text+='\n'+('Complete priced schedule' if s.get('total_complete') else 'Partial schedule · 缺项见 UNRESOLVED')
            if s.get('priced_subtotals'): text+=' · '+', '.join(f'{currency} {amount:.2f} priced' for currency,amount in s['priced_subtotals'].items())
        else:
            text=f"Fault: {s.get('lost_premises',0)} IMB affected · {s.get('lost_known_households',0)} known households\n{s.get('lost_unknown_household_premises',0)} unknown household counts · {len(candidates)} bypass candidates"
            text+='\nGraph restoration only · 独立性与可投产状态未认证'
        self.summary.setText(text); self.details.setPlainText('Saved: '+str(self.last_directory)+'\n'+json.dumps(s,ensure_ascii=False,indent=2))
        self.apply.setEnabled(bool(candidates)); self.export.setEnabled(True); self.rates_template.setEnabled(kind=='QUANTITIES')

    def describe(self):
        row=self.table.currentRow()
        if row>=0 and self.table.item(row,0):
            data=self.table.item(row,0).data(Qt.UserRole)
            self.details.setPlainText(json.dumps({k:v for k,v in data.items() if k not in ('geometry','additions','updates')},ensure_ascii=False,indent=2))

    def locate_selected(self):
        row=self.table.currentRow()
        if row<0: return
        identity=self.table.item(row,0).data(Qt.UserRole).get('object_id')
        if identity in self.wb.records: self.wb._select([identity]); self.wb.layers.zoom([identity])

    def highlight_result(self):
        if not self.result: return
        ids=list(dict.fromkeys(r.get('object_id') for r in self.result.get('map_features',[]) if r.get('object_id') in self.wb.records))
        if ids: self.wb._select(ids); self.wb.layers.zoom(ids)

    def apply_selected(self):
        try:
            self.ensure_current()
            ids=[self.table.item(r,0).data(Qt.UserRole)['id'] for r in range(self.table.rowCount()) if self.table.item(r,0).checkState()==Qt.Checked]
            self.wb.editor.stop_tools(); path=fork_scenario(self.project,self.snapshot,self.result,ids,self.road_layer())
            self.result=None; self.table.setRowCount(0); self.apply.setEnabled(False); self.export.setEnabled(False)
            self.wb.refresh(); self.summary.setText('保护草案已另存：'+str(path)+'\n请复跑故障分析，并在 Quantities / Delta 核算增量。')
        except Exception as error: self.fail(error)

    def export_csv(self,path=None):
        try:
            self.ensure_current()
            if not isinstance(path,(str,Path)): path=QFileDialog.getSaveFileName(self,'Export engineering schedule',str(self.last_directory/'items.csv'),'CSV (*.csv)')[0]
            if path:
                result=(dict(self.result,rows=self.display_rows,unresolved=[]) if self.result['kind']=='QUANTITIES' and self.view.currentData()!='ITEMS' else self.result)
                write_result_csv(path,result); self.details.setPlainText('CSV: '+str(path))
        except Exception as error: self.fail(error)

    def export_rates_template(self,path=None):
        try:
            self.ensure_current()
            if not isinstance(path,(str,Path)): path=QFileDialog.getSaveFileName(self,'Rate catalogue template',str(self.last_directory/'rates.csv'),'CSV (*.csv)')[0]
            if not path: return
            keys=sorted({(r['item_code'],r['specification'],r['unit']) for r in self.result['rows'] if r.get('item_code')},key=lambda key:tuple(str(v or '') for v in key))
            with Path(path).open('w',encoding='utf-8-sig',newline='') as stream:
                writer=csv.writer(stream); writer.writerow(['item_code','specification','unit','unit_price','currency'])
                for key in keys: writer.writerow([_csv_cell(v) for v in key]+['',''])
            self.details.setPlainText('填写 unit_price / currency 后导入：'+str(path))
        except Exception as error: self.fail(error)

    def load_rates(self,path=None):
        try:
            if not isinstance(path,(str,Path)): path=QFileDialog.getOpenFileName(self,'Load rate catalogue','','CSV (*.csv)')[0]
            if not path: return
            with Path(path).open(encoding='utf-8-sig',newline='') as stream:
                reader=csv.DictReader(stream)
                if not {'item_code','specification','unit','unit_price','currency'}<=set(reader.fieldnames or []): raise ValueError('单价表缺少必需列，请先导出模板。')
                records=[]
                for row in reader:
                    if not row.get('specification','').strip():
                        if row.get('unit_price','').strip(): raise ValueError('未知规格不能定价，请先补全对象规格并重新导出。')
                        continue
                    if not row.get('unit_price','').strip(): row['unit_price']=None
                    records.append(row)
            self.catalogue=records; self.rates_label.setText(f'Rates: {len(records)} items · {Path(path).name}'); self.changed()
        except Exception as error: self.fail(error)

    def clear_rates(self):
        self.catalogue=[]; self.rates_label.setText('Rates: none · 不推测市场价格'); self.changed()

    def load_baseline(self,path=None):
        try:
            if not isinstance(path,(str,Path)): path=QFileDialog.getOpenFileName(self,'Select previous input snapshot','','JSON (*.json)')[0]
            if not path: return
            data=json.loads(Path(path).read_text(encoding='utf-8')); fingerprint(data)
            self.baseline=data; self.baseline_label.setText('Baseline: '+Path(path).name); self.changed()
        except Exception as error: self.fail(error)

    def fail(self,error):
        self.last_error=str(error); self.summary.setText(str(error)); self.apply.setEnabled(False); self.export.setEnabled(False)
        self.wb.iface.messageBar().pushWarning('FiberWeave',str(error))

    def cancel_task(self):
        if self.task: self.task.cancel()

    def dispose(self):
        self.closed=True; self.cancel_task()
