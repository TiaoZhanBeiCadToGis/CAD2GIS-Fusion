"""Native task UI for bundled cold survey solving; no stored-result fake run."""
from pathlib import Path
from datetime import datetime
from uuid import uuid4
import os,sys,json
from qgis.PyQt.QtCore import Qt,QProcess,QTimer,QUrl
from qgis.PyQt.QtGui import QDesktopServices,QColor
from qgis.PyQt.QtWidgets import QWidget,QVBoxLayout,QHBoxLayout,QFormLayout,QLineEdit,QPushButton,QFileDialog,QLabel,QProgressBar,QComboBox,QTableWidget,QTableWidgetItem,QPlainTextEdit,QMessageBox,QHeaderView
from qgis.core import QgsProject,QgsApplication,QgsCoordinateTransform,QgsRectangle

class ColdDesignPanel(QWidget):
    def __init__(self,wb):
        super().__init__(wb);self.wb=wb;self.process=None;self.result=None;self.output=None;self._buffer=''
        self.plugin_root=Path(__file__).resolve().parents[4]
        self.runtime=self.plugin_root/'engine/cold_runtime'
        layout=QVBoxLayout(self);title=QLabel('从场勘重新设计');title.setStyleSheet('font-size:18px;font-weight:600');layout.addWidget(title)
        note=QLabel('保留人工确认的固定点位、需求和楼内走向，重新生成室外路由。成本与纯长度采用同一套九类约束。');note.setWordWrap(True);layout.addWidget(note)
        form=QFormLayout();self.survey=QLineEdit(str(self.plugin_root/'surveys/Plan/plan-survey.json'));self.outdir=QLineEdit(str(Path.home()/'Documents/FiberWeave设计'))
        for label,field,callback in [('场勘清单',self.survey,self.choose_survey),('成果目录',self.outdir,self.choose_output)]:
            row=QHBoxLayout();row.addWidget(field);button=QPushButton('选择');button.clicked.connect(callback);row.addWidget(button);form.addRow(label,row)
        layout.addLayout(form)
        row=QHBoxLayout();self.start=QPushButton('重新求解两套方案');self.start.setProperty('role','primary');self.cancel=QPushButton('取消计算');self.cancel.setEnabled(False);self.saved=QPushButton('打开已保存结果');row.addWidget(self.start);row.addWidget(self.cancel);row.addWidget(self.saved);layout.addLayout(row)
        self.progress=QProgressBar();self.progress.setValue(0);layout.addWidget(self.progress);self.status=QLabel('准备就绪');self.status.setWordWrap(True);layout.addWidget(self.status)
        self.mode=QComboBox();self.mode.addItem('成本候选','COST');self.mode.addItem('纯长度候选','LENGTH');layout.addWidget(self.mode)
        self.metrics=QTableWidget(0,4);self.metrics.setHorizontalHeaderLabels(['指标','人工原方案','成本候选','纯长度候选']);self.metrics.setEditTriggers(QTableWidget.NoEditTriggers);self.metrics.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch);self.metrics.setMinimumHeight(200);layout.addWidget(self.metrics)
        self.rules=QTableWidget(0,2);self.rules.setHorizontalHeaderLabels(['约束','当前候选结果']);self.rules.setEditTriggers(QTableWidget.NoEditTriggers);self.rules.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch);layout.addWidget(self.rules)
        row=QHBoxLayout();self.load=QPushButton('加载候选图层');self.open_project=QPushButton('打开完整工程');self.report=QPushButton('完整指标与审查清单');row.addWidget(self.load);row.addWidget(self.open_project);row.addWidget(self.report);layout.addLayout(row)
        for b in [self.load,self.open_project,self.report]:b.setEnabled(False)
        self.detail=QPlainTextEdit();self.detail.setReadOnly(True);self.detail.setMaximumHeight(85);layout.addWidget(self.detail)
        self.start.clicked.connect(self.run);self.cancel.clicked.connect(self.cancel_job);self.saved.clicked.connect(self.choose_result);self.load.clicked.connect(self.load_layers);self.open_project.clicked.connect(self.open_full_project);self.report.clicked.connect(self.open_report);self.mode.currentIndexChanged.connect(self.refresh_rules)

    def choose_survey(self):
        path,_=QFileDialog.getOpenFileName(self,'选择场勘输入清单',self.survey.text(),'场勘清单 (*.json)')
        if path:self.survey.setText(path)
    def choose_output(self):
        path=QFileDialog.getExistingDirectory(self,'选择成果保存目录',self.outdir.text())
        if path:self.outdir.setText(path)
    def choose_result(self):
        path,_=QFileDialog.getOpenFileName(self,'打开已保存的方案结果',self.outdir.text(),'方案结果 (*.json)')
        if path:self.show_result(Path(path))
    def worker_python(self):
        if Path(sys.executable).name.lower() in ('python.exe','python3.exe','python'):return sys.executable
        choices=[Path(os.environ.get('OSGEO4W_ROOT',''))/'bin/python.exe',Path(QgsApplication.prefixPath()).parents[1]/'bin/python.exe']
        return str(next(p for p in choices if p.is_file()))
    def run(self):
        if self.process and self.process.state()!=QProcess.NotRunning:return
        from cad2gis.design.cold_start_job import resolve_survey
        try:
            resolve_survey(self.survey.text());self.output=Path(self.outdir.text()).expanduser()/('Plan_'+datetime.now().strftime('%Y%m%d_%H%M%S')+'_'+uuid4().hex[:5]);self.output.mkdir(parents=True)
            request=self.output/'request.json';request.write_text(json.dumps({'survey_manifest':str(Path(self.survey.text()).resolve()),'output_directory':str(self.output.resolve())},ensure_ascii=False,indent=2),'utf8')
            self.process=QProcess(self);self.process.setProcessChannelMode(QProcess.MergedChannels);self.process.readyReadStandardOutput.connect(self.read_progress);self.process.finished.connect(self.finished)
            self._buffer='';self.result=None;self.start.setEnabled(False);self.saved.setEnabled(False);self.cancel.setEnabled(True)
            for b in [self.load,self.open_project,self.report]:b.setEnabled(False)
            self.progress.setValue(0);self.status.setText('正在准备场勘输入');self.process.start(self.worker_python(),[str(self.runtime/'runtime/cold_worker.py'),str(request)])
            if not self.process.waitForStarted(3000):raise RuntimeError('计算进程未能启动，请检查QGIS Python运行环境。')
        except Exception as e:
            self.start.setEnabled(True);self.saved.setEnabled(True);self.cancel.setEnabled(False);QMessageBox.warning(self,'无法开始设计',str(e))
    def read_progress(self):
        self._buffer+=bytes(self.process.readAllStandardOutput()).decode('utf8','replace')
        while '\n' in self._buffer:
            line,self._buffer=self._buffer.split('\n',1)
            try:event=json.loads(line)
            except ValueError:
                if line.strip():self.detail.setPlainText(line[-1000:])
                continue
            if 'percent' in event:self.progress.setValue(event['percent'])
            if event.get('status')=='COMPLETE':
                self.status.setText('两套方案已完成求解与当前规则核验');self.show_result(Path(event['result_manifest']))
            elif event.get('status') in ('FAILED','CANCELLED'):self.status.setText(event.get('reason','任务已取消'));self.detail.setPlainText(event.get('log',''))
            else:self.status.setText(event.get('label',event.get('phase','正在计算')))
    def finished(self,code,*_):
        self.read_progress();self.start.setEnabled(True);self.saved.setEnabled(True);self.cancel.setEnabled(False)
        if code and not self.result and '取消' not in self.status.text():self.status.setText('本次计算未完成，请查看阶段日志；原工程保持。')
    def cancel_job(self):
        if self.output and self.process and self.process.state()!=QProcess.NotRunning:
            (self.output/'cancel.request').write_text('USER_CANCEL','utf8');self.cancel.setEnabled(False);self.status.setText('正在停止本次计算')
    def show_result(self,path):
        try:
            from cad2gis.design.cold_start_job import verify_result
            data=verify_result(path,self.runtime/'config/plan_constraints_20261105.json')
            if data.get('status')!='CURRENT_NINE_CATEGORY_RESEARCH_RULES_CHECKED':raise ValueError('这份结果尚未完成当前约束核验。')
            for mode in ['COST','LENGTH']:
                audit=json.loads((path.parent/'delivery'/mode/'constraint-audit.json').read_text('utf8'))
                if not audit.get('eligible_for_selection'):raise ValueError(mode+'候选未通过完整门控。')
            self.result=data;self.output=path.parent;rows=data['metrics'][:6];self.metrics.setRowCount(len(rows))
            for i,row in enumerate(rows):
                for j,value in enumerate(row):self.metrics.setItem(i,j,QTableWidgetItem(f'{value:.2f}' if isinstance(value,float) else str(value)))
            self.refresh_rules()
            for b in [self.load,self.open_project,self.report]:b.setEnabled(True)
            self.status.setText('已保存方案，可切换候选、检查指标并加载图层。')
        except Exception as e:QMessageBox.warning(self,'无法读取方案',str(e))
    def refresh_rules(self,*_):
        if not self.result:return
        mode=self.mode.currentData();proof=json.loads((self.output/'delivery'/mode/'constraint-audit.json').read_text('utf8'));names=['固定点位与楼内源线','层级与连通','完整需求分配','容量、芯数与端口','建筑避让与入口','道路通行','承载与安装关联','技术点与井距审查','字段与交付结构'];self.rules.setRowCount(9)
        for i,name in enumerate(names):
            state=proof['categories'][str(i+1)];self.rules.setItem(i,0,QTableWidgetItem(name));self.rules.setItem(i,1,QTableWidgetItem('通过，缺失属性已披露' if state=='PASS_WITH_DISCLOSED_GAPS' else '通过' if state=='PASS' else state))
        q=proof['details']['fresh_verification'];well=proof['details']['well_review'];self.detail.setPlainText(f"必需属性待确认 {q['mandatory_missing_count']} 项；井距审查保留 {len(well['current_pairs'])} 组。现场许可与实际楼高仍按证据核实。")
    def project_path(self):
        label='成本候选' if self.mode.currentData()=='COST' else '纯长度候选'
        return self.output/'delivery'/self.mode.currentData()/'QGIS'/('Plan_从零求解_'+label+'.qgz')
    def load_layers(self):
        if not self.result:return
        from cad2gis.design.cold_start_job import verify_result
        try:verify_result(self.output/'新方案交付与指标.json',self.runtime/'config/plan_constraints_20261105.json')
        except ValueError as e:QMessageBox.warning(self,'方案需要重新核验',str(e));return
        source=QgsProject()
        if not source.read(str(self.project_path())):QMessageBox.warning(self,'加载失败','无法读取候选工程。');return
        project=QgsProject.instance();group=project.layerTreeRoot().insertGroup(0,'FiberWeave 新方案 · '+self.mode.currentText()+' · '+self.output.name)
        for node in source.layerTreeRoot().findLayers():
            layer=node.layer().clone();layer.setCustomProperty('fiberweave/cold_start_candidate',str(self.output));project.addMapLayer(layer,False);group.addLayer(layer).setItemVisibilityChecked(node.itemVisibilityChecked())
        extent=source.viewSettings().defaultViewExtent();target=self.wb.canvas.mapSettings().destinationCrs();origin=extent.crs() if extent.crs().isValid() else source.crs()
        view=QgsCoordinateTransform(origin,target,project).transformBoundingBox(QgsRectangle(extent)) if origin!=target else QgsRectangle(extent)
        self.wb.canvas.setExtent(view);self.wb.canvas.refresh();source.clear();self.status.setText('候选已作为独立图层组加载，原图层保留。')
    def open_full_project(self):
        if self.result:
            from cad2gis.design.cold_start_job import verify_result
            try:verify_result(self.output/'新方案交付与指标.json',self.runtime/'config/plan_constraints_20261105.json')
            except ValueError as e:QMessageBox.warning(self,'方案需要重新核验',str(e));return
            self.wb.iface.addProject(str(self.project_path()))
    def open_report(self):
        if self.result:QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.output/'打开查看_Plan新方案与指标.html')))
    def dispose(self):
        self.cancel_job()
        if self.process and self.process.state()!=QProcess.NotRunning:self.process.waitForFinished(3500)
