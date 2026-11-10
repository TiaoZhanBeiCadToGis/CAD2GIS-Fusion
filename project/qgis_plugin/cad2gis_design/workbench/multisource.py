"""Native project-specific multi-source ground, routing and timing workflow."""
from pathlib import Path
from datetime import datetime
from uuid import uuid4
import os,sys,json
from qgis.PyQt.QtCore import QProcess,QUrl,QTimer
from qgis.PyQt.QtGui import QDesktopServices
from qgis.PyQt.QtWidgets import QWidget,QVBoxLayout,QHBoxLayout,QFormLayout,QLineEdit,QPushButton,QComboBox,QLabel,QProgressBar,QTableWidget,QTableWidgetItem,QHeaderView,QCheckBox,QFileDialog,QMessageBox,QPlainTextEdit,QDialog
from qgis.core import QgsProject,QgsApplication,QgsCoordinateTransform,QgsRectangle,QgsLayerTreeGroup
from .adaptive_layout import FlowLayout

class MultisourceRoutingPanel(QWidget):
    def __init__(self,wb,registry_path=None):
        super().__init__(wb);self.wb=wb;self.plugin_root=Path(__file__).resolve().parents[4];self.runtime=self.plugin_root/'engine/cold_runtime';self.output=None;self.process=None;self._buffer='';self.result={};self.manual_editor=None;self._manual_revision_directory=None
        self.registry_path=Path(registry_path) if registry_path is not None else Path.home()/'Documents/FiberWeave项目/projects.json';self._registered_projects={};self._selected_manifest={};self._generic_blocking_issues=[];self._input_report=None
        layout=QVBoxLayout(self);title=QLabel('多源通行网络与方案设计');title.setStyleSheet('font-size:18px;font-weight:600');layout.addWidget(title)
        note=QLabel('生成研究地面参考，再求解成本与长度候选。固定资产保持原位，参考边界与研究假设单独显示。');note.setWordWrap(True);layout.addWidget(note)
        form=QFormLayout();self.project_choice=QComboBox()
        for key,label in [('Plan','Plan · Esri / OSM优先核对'),('EJA02','EJA02 · Google / Esri对照')]:self.project_choice.addItem(label,key)
        project_actions=FlowLayout();self.new_project=QPushButton('新建项目');self.configure_project=QPushButton('导入与配置');self.open_project=QPushButton('打开项目')
        for button in [self.new_project,self.configure_project,self.open_project]:project_actions.addWidget(button)
        layout.addLayout(project_actions)
        self.surface_model=QComboBox();self.surface_model.addItem('简化几何参考（推荐）','PRIMITIVES');self.surface_model.addItem('影像分割参考','VISION');self.surface_model.addItem('已复核 GIS 三类地面','IMPORTED');self._surface_preferences={};self._shared_entry_preferences={}
        self.primary_source=QComboBox();self.primary_source.addItem('Esri 卫星影像','Esri');self.primary_source.addItem('Google 卫星影像','Google');self._image_preferences={}
        self.manifest=QLineEdit();self.outdir=QLineEdit(str(Path.home()/'Documents/FiberWeave多源设计'));self.model_python=QLineEdit();self.building_model=QLineEdit();self.road_model=QLineEdit();form.addRow('项目',self.project_choice)
        self.surface_model_label=QLabel('地面建模');form.addRow(self.surface_model_label,self.surface_model)
        self.allow_shared_boundary_entry=QCheckBox('允许主干沿楼栋共边入群');form.addRow(self.allow_shared_boundary_entry)
        self.policy_note=QLabel('只控制主干共边入群，正常入楼和源楼内线保留。新选择需重新生成后生效。');self.policy_note.setWordWrap(True);form.addRow(self.policy_note)
        self.source_label=QLabel('影像核对底图');form.addRow(self.source_label,self.primary_source)
        self.source_note=QLabel();self.source_note.setWordWrap(True);form.addRow(self.source_note);self.model_input_rows=[]
        self.source_upstream_label=QLabel('既有上联处理口径')
        self.source_upstream_policy=QComboBox()
        self.source_upstream_policy.addItem('严格核验既有上联（默认）','STRICT_VERIFIED')
        self.source_upstream_policy.addItem('既有上联仅作待核背景，概算只含本次设计','PRESERVE_PENDING_CONTEXT')
        self.source_upstream_policy.setEnabled(False)
        self.source_upstream_policy.setToolTip('当前项目冻结口径；通过“导入与配置”明确修改并保存，不按缺失资料自动切换。')
        form.addRow(self.source_upstream_label,self.source_upstream_policy)
        for text,field,folder in [('项目清单',self.manifest,False),('成果目录',self.outdir,True),('本地模型Python',self.model_python,False),('建筑模型',self.building_model,False),('道路模型',self.road_model,False)]:
            container=QWidget();row=QHBoxLayout(container);row.setContentsMargins(0,0,0,0);row.addWidget(field);button=QPushButton('选择');button.clicked.connect(lambda _=False,f=field,d=folder:self.pick(f,d));row.addWidget(button);label=QLabel(text);form.addRow(label,container)
            if field in [self.model_python,self.building_model,self.road_model]:self.model_input_rows.append((label,container))
        layout.addLayout(form);self.accept=QCheckBox('采用保守研究边界与具名假设');self.accept.setChecked(True);layout.addWidget(self.accept)
        research_note=QLabel('研究假设保留待核，不视为实勘或施工许可。');research_note.setWordWrap(True);layout.addWidget(research_note)
        row=FlowLayout();self.prepare=QPushButton('生成通行网络');self.solve=QPushButton('求解成本与长度');self.all=QPushButton('通行网络＋双方案');self.cancel=QPushButton('取消');self.cancel.setEnabled(False)
        for button in [self.prepare,self.solve,self.all,self.cancel]:row.addWidget(button)
        layout.addLayout(row);self.progress=QProgressBar();layout.addWidget(self.progress);self.status=QLabel('先选择项目，可先生成通行面查看待核项。');self.status.setWordWrap(True);layout.addWidget(self.status)
        self.timings=QTableWidget(0,4);self.timings.setHorizontalHeaderLabels(['阶段','状态','耗时/秒','本轮执行方式']);self.timings.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch);self.timings.setEditTriggers(QTableWidget.NoEditTriggers);self.timings.setMinimumHeight(170);layout.addWidget(self.timings)
        self.metrics=QTableWidget(0,3);self.metrics.setHorizontalHeaderLabels(['指标','成本候选','长度候选']);self.metrics.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch);self.metrics.setEditTriggers(QTableWidget.NoEditTriggers);layout.addWidget(self.metrics)
        self.mode=QComboBox();self.mode.addItem('成本候选','COST');self.mode.addItem('长度候选','LENGTH');layout.addWidget(self.mode)
        row=FlowLayout();self.load_surface=QPushButton('加载通行面与待核项');self.load_result=QPushButton('加载当前候选');self.open_report=QPushButton('审查与阶段耗时');self.saved=QPushButton('打开已有任务');self.reference=QPushButton('查看本次核验成果')
        self.manual=QPushButton('开始人工修订')
        for b in [self.load_surface,self.load_result,self.manual,self.open_report,self.saved,self.reference]:row.addWidget(b)
        layout.addLayout(row);self.detail=QPlainTextEdit();self.detail.setReadOnly(True);self.detail.setMaximumHeight(80);layout.addWidget(self.detail)
        self.prepare.clicked.connect(lambda:self.run('PREPARE'));self.solve.clicked.connect(lambda:self.run('SOLVE'));self.all.clicked.connect(lambda:self.run('ALL'));self.cancel.clicked.connect(self.cancel_job);self.project_choice.currentIndexChanged.connect(self.select_project);self.load_surface.clicked.connect(lambda:self.load_project('surfaces'));self.load_result.clicked.connect(lambda:self.load_project('results'));self.open_report.clicked.connect(self.report);self.saved.clicked.connect(self.choose_saved)
        self.reference.clicked.connect(self.open_reference)
        self.manual.clicked.connect(self.open_manual_editor)
        self.new_project.clicked.connect(lambda:self.edit_project(False));self.configure_project.clicked.connect(lambda:self.edit_project(True));self.open_project.clicked.connect(self.choose_project)
        self.primary_source.currentIndexChanged.connect(self.source_changed)
        self.surface_model.currentIndexChanged.connect(self.surface_model_changed)
        self.allow_shared_boundary_entry.toggled.connect(self.shared_entry_changed)
        self.timer=QTimer(self);self.timer.setInterval(700);self.timer.timeout.connect(self.refresh_state);self._load_registry();self.select_project()
    def current_project_id(self):
        key=self.project_choice.currentData();return self._registered_projects.get(key,{}).get('project_id',key)
    def current_manifest(self):
        return self.manifest.text()
    def is_generic_project(self):
        return self._selected_manifest.get('solver_kind')=='GENERIC'
    @staticmethod
    def _manifest_path(value,manifest):
        root=Path(manifest).parent;raw=json.loads(Path(manifest).read_text('utf-8-sig'));data=str(raw.get('data_directory',root)).replace('${SURVEY_ROOT}',str(root))
        data_root=Path(data);data_root=data_root if data_root.is_absolute() else root/data_root
        value=str(value).replace('${SURVEY_ROOT}',str(root)).replace('${DATA_ROOT}',str(data_root));path=Path(value)
        return path if path.is_absolute() else data_root/path
    def _load_registry(self):
        if not self.registry_path.is_file():return
        try:
            data=json.loads(self.registry_path.read_text('utf-8-sig'));records=data.get('projects',[]) if isinstance(data,dict) else data
            for record in records:
                if not isinstance(record,dict) or not all(record.get(k) for k in ('manifest_path','project_id','name')):continue
                key=record.get('key') or 'custom:'+uuid4().hex
                if key in {'Plan','EJA02'} or key in self._registered_projects:key='custom:'+uuid4().hex
                self._registered_projects[key]=dict(record,key=key);self.project_choice.addItem(record['name']+' · '+record['project_id'],key)
        except (OSError,ValueError,TypeError) as error:self.detail.setPlainText('项目列表读取失败，预设仍可使用：'+str(error))
    def _save_registry(self):
        self.registry_path.parent.mkdir(parents=True,exist_ok=True);temporary=self.registry_path.with_name(self.registry_path.name+'.'+uuid4().hex+'.tmp')
        temporary.write_text(json.dumps({'format':'fiberweave.project-registry.v1','projects':list(self._registered_projects.values())},ensure_ascii=False,indent=2),'utf8');os.replace(temporary,self.registry_path)
    def register_project(self,manifest_path,select=True,persist=True):
        path=Path(manifest_path).expanduser().resolve();data=json.loads(path.read_text('utf-8-sig'))
        if data.get('format')!='fiberweave.multisource-survey.v1' or not data.get('project_id'):raise ValueError('请选择有效的 FiberWeave 项目清单 project.json')
        if data.get('solver_kind')!='GENERIC' and data['project_id'] not in {'Plan','EJA02'}:raise ValueError('任意新项目清单必须声明 solver_kind=GENERIC')
        key=next((key for key,record in self._registered_projects.items() if os.path.normcase(record['manifest_path'])==os.path.normcase(str(path))),None)
        name=str(data.get('name') or data['project_id'])
        if key is None:key='custom:'+uuid4().hex
        self._registered_projects[key]={'key':key,'manifest_path':str(path),'project_id':str(data['project_id']),'name':name}
        index=self.project_choice.findData(key)
        if index<0:self.project_choice.addItem(name+' · '+str(data['project_id']),key);index=self.project_choice.count()-1
        else:self.project_choice.setItemText(index,name+' · '+str(data['project_id']))
        if persist:self._save_registry()
        if select:
            self.project_choice.setCurrentIndex(index);self.select_project()
        return key
    def choose_project(self):
        path=QFileDialog.getOpenFileName(self,'打开设计项目清单',str(self.registry_path.parent),'项目清单 (project.json *.json)')[0]
        if path:
            try:self.register_project(path)
            except (OSError,ValueError,KeyError) as error:QMessageBox.warning(self,'无法打开项目',str(error))
    def edit_project(self,existing=False):
        if self.process and self.process.state()!=QProcess.NotRunning:return
        from .generic_project import GenericProjectDialog
        manifest=self.current_manifest() if existing and self.is_generic_project() else None
        dialog=GenericProjectDialog(self.plugin_root,self,existing_manifest=manifest)
        accepted=dialog.exec_()==QDialog.Accepted
        result=dialog.created_project if accepted else dialog.last_result
        if result and result.get('manifest_path'):
            try:self.register_project(result['manifest_path'])
            except (OSError,ValueError,KeyError) as error:QMessageBox.warning(self,'项目列表保存失败',str(error))
    def pick(self,field,folder):
        value=QFileDialog.getExistingDirectory(self,'选择目录',field.text()) if folder else QFileDialog.getOpenFileName(self,'选择文件',field.text(),'所有文件 (*)')[0]
        if value:field.setText(value)
    def select_project(self):
        self._manual_revision_directory=None
        self.output=None;self.result={};self.metrics.setRowCount(0);self.timings.setRowCount(0);self.progress.setValue(0)
        key=self.project_choice.currentData();pid=self.current_project_id();record=self._registered_projects.get(key)
        path=Path(record['manifest_path']) if record else self.plugin_root/'surveys/multisource'/pid/'project.json';self.manifest.setText(str(path));self._selected_manifest={};self._generic_blocking_issues=[];self._input_report=None
        if path.exists():
            try:self._selected_manifest=json.loads(path.read_text('utf-8-sig'))
            except (ValueError,OSError) as error:self.status.setText('项目清单读取失败：'+str(error))
        generic=self.is_generic_project();config=self._selected_manifest.get('config',{})
        upstream=config.get('source_upstream_policy','STRICT_VERIFIED')if generic else'STRICT_VERIFIED'
        self.source_upstream_policy.setCurrentIndex(self.source_upstream_policy.findData(upstream))
        if upstream not in {'STRICT_VERIFIED','PRESERVE_PENDING_CONTEXT'}:
            self._generic_blocking_issues.append('INVALID_SOURCE_UPSTREAM_POLICY:'+str(upstream))
        self.surface_model.blockSignals(True);self.surface_model.setCurrentIndex(self.surface_model.findData('IMPORTED' if generic else self._surface_preferences.get(key,'VISION' if pid=='EJA02' else 'PRIMITIVES')));self.surface_model.blockSignals(False)
        self.allow_shared_boundary_entry.blockSignals(True);self.allow_shared_boundary_entry.setChecked(config.get('allow_shared_boundary_entry',False) if generic else self._shared_entry_preferences.get(key,pid=='Plan'));self.allow_shared_boundary_entry.blockSignals(False)
        self.accept.setChecked(True)
        if generic:
            try:
                result_path=path.parent/'import-result.json';result=json.loads(result_path.read_text('utf-8-sig')) if result_path.is_file() else {}
                self._generic_blocking_issues.extend(result.get('blocking_issues',[]));self._input_report=result.get('report_path')
                input_path=self._manifest_path(config.get('generic_input','${DATA_ROOT}/project-input.json'),path)
                if input_path.is_file():self._generic_blocking_issues=list(dict.fromkeys([*self._generic_blocking_issues,*json.loads(input_path.read_text('utf-8-sig')).get('blocking_issues',[])]))
                else:self._generic_blocking_issues.append('PROJECT_INPUT_MISSING:'+str(input_path))
                if not self._input_report and (path.parent/'输入核验.html').is_file():self._input_report=str(path.parent/'输入核验.html')
            except (OSError,ValueError,TypeError) as error:self._generic_blocking_issues=['PROJECT_INPUT_UNREADABLE:'+str(error)]
            self.status.setText('输入存在阻断，请在“导入与配置”补充后重新创建。' if self._generic_blocking_issues else '已选择通用项目；先复核导入地面，再求解成本与长度候选。')
            self.detail.setPlainText('\n'.join(str(x) for x in self._generic_blocking_issues)+ ('\n输入核验：'+str(self._input_report) if self._input_report else ''))
        self.update_surface_model_ui();self._update_project_controls()
        if not path.is_file():
            self.model_python.clear();self.building_model.clear();self.road_model.clear()
            self.status.setText('尚未加载此项目数据。点击“新建项目”接入自己的工程，或“打开项目”选择独立样例包中的 project.json。')
            self.detail.setPlainText('插件代码包不包含大型样例影像缓存；原有本地样例文件和已注册项目保持不变。')
        if path.exists():
            d=self._selected_manifest;config=d.get('model_config',{});self.model_python.setText(config.get('model_python',''));self.building_model.setText(config.get('models',{}).get('BUILDING',{}).get('path',''));self.road_model.setText(config.get('models',{}).get('ROAD',{}).get('path',''))
            provider=self._image_preferences.get(self.project_choice.currentData(),d.get('config',{}).get('primary_provider','Esri' if self.project_choice.currentData()=='Plan' else 'Google'))
            self.primary_source.blockSignals(True);self.primary_source.setCurrentIndex(self.primary_source.findData(provider));self.primary_source.blockSignals(False)
    def _update_project_controls(self):
        busy=bool(self.process and self.process.state()!=QProcess.NotRunning);manual=bool(self.manual_editor and self.manual_editor.state!='CLOSED');generic=self.is_generic_project();enabled=not busy and not manual
        for button in [self.new_project,self.configure_project,self.open_project]:button.setEnabled(enabled)
        self.primary_source.setEnabled(enabled and not generic);self.surface_model.setEnabled(enabled and not generic);self.allow_shared_boundary_entry.setEnabled(enabled and not generic)
        if self._generic_blocking_issues or not Path(self.manifest.text()).is_file():
            for button in [self.prepare,self.solve,self.all]:button.setEnabled(False)
        elif enabled:
            for button in [self.prepare,self.solve,self.all]:button.setEnabled(True)
            if self._manual_revision_directory:self.all.setEnabled(False)
    def update_surface_model_ui(self):
        generic=self.is_generic_project();primitive=self.surface_model.currentData()=='PRIMITIVES'
        self.source_upstream_label.setVisible(generic);self.source_upstream_policy.setVisible(generic)
        self.surface_model.model().item(self.surface_model.findData('IMPORTED')).setEnabled(generic)
        for label,container in self.model_input_rows:label.setVisible(not primitive and not generic);container.setVisible(not primitive and not generic)
        self.surface_model.setVisible(not generic);self.surface_model_label.setVisible(not generic);self.primary_source.setVisible(not generic);self.source_label.setVisible(not generic);self.policy_note.setVisible(not generic)
        if generic:
            self.prepare.setText('复核导入地面');self.all.setText('复核地面＋双方案')
            upstream_note='既有上联仅作待核背景，概算只含本次设计；原始上联单独保留，不视为连通已核验。'if self.source_upstream_policy.currentData()=='PRESERVE_PENDING_CONTEXT'else'既有上联采用严格核验口径；缺失资料不会自动转为待核背景。'
            if self.source_upstream_policy.currentData()is None:upstream_note='既有上联处理口径无效，请通过“导入与配置”明确选择并保存。'
            self.source_note.setText('使用项目已复核地面；源需求、固定点位和显式归属随项目冻结。'+upstream_note);return
        self.prepare.setText('生成简化参考面' if primitive else '生成通行网络');self.all.setText('简化参考面＋双方案' if primitive else '通行网络＋双方案');self.source_label.setText('影像核对底图' if primitive else '建模主影像')
        self.source_note.setText('用简单建筑几何和道路矩形段生成参考面；影像仅用于底图核对，非实时分割结果。' if primitive else '主影像用于生成建筑、道路与通行面，另一来源与OSM辅助核对；更换后重新生成通行网络。')
    def surface_model_changed(self,*_):
        self._surface_preferences[self.project_choice.currentData()]=self.surface_model.currentData();self.update_surface_model_ui()
        self.status.setText('已保留人工修订，生成时优先应用已复核修订。' if self._manual_revision_directory else '地面建模选择仅影响下次生成；已有准备成果继续按原来源求解。')
    def shared_entry_changed(self,*_):
        self._shared_entry_preferences[self.project_choice.currentData()]=self.allow_shared_boundary_entry.isChecked()
        self.status.setText('共边规则已更改，请先重新生成参考面。已有成果和人工修订已保留，可继续查看。')
    def source_changed(self,*_):
        self._manual_revision_directory=None
        self.all.setEnabled(True)
        self._image_preferences[self.project_choice.currentData()]=self.primary_source.currentData()
        self.output=None;self.result={};self.metrics.setRowCount(0);self.timings.setRowCount(0);self.progress.setValue(0)
        self.status.setText(('核对底图' if self.surface_model.currentData()=='PRIMITIVES' else '建模主影像')+'已设为'+self.primary_source.currentData()+'，请重新生成地面参考。')
    @staticmethod
    def prepared_surface_model(prepared):
        data=json.loads((Path(prepared)/'prepared-proof.json').read_text('utf8'));model=data.get('surface_model','VISION')
        if model not in {'PRIMITIVES','VISION','IMPORTED'}:raise ValueError('准备成果中的地面建模来源无法识别。')
        return model
    @staticmethod
    def prepared_shared_entry_policy(prepared,project_id):
        data=json.loads((Path(prepared)/'prepared-proof.json').read_text('utf8'));policy=data.get('allow_shared_boundary_entry',project_id=='Plan')
        if type(policy) is not bool:raise ValueError('准备成果中的共边入群策略必须为布尔值。')
        return policy
    def restore_source(self,directory):
        self._manual_revision_directory=None
        self.all.setEnabled(True);directory=Path(directory);provider=None;model=None;policy=None
        frozen_manifest=directory/'source-bundle/project.json'
        if frozen_manifest.is_file():
            frozen=json.loads(frozen_manifest.read_text('utf-8-sig'))
            if frozen.get('solver_kind')=='GENERIC':self.register_project(frozen_manifest)
            else:self.manifest.setText(str(frozen_manifest))
        for name in ['resolved-survey.json','multisource-result.json']:
            path=directory/name
            if not path.is_file():continue
            data=json.loads(path.read_text('utf8'));config=data.get('config',{});value=config.get('primary_provider',data.get('primary_provider'));surface=data.get('surface_model',config.get('surface_model'))
            if value in {'Google','Esri'}:provider=value
            if surface in {'PRIMITIVES','VISION','IMPORTED'}:model=surface
            shared=data.get('allow_shared_boundary_entry',config.get('allow_shared_boundary_entry'))
            if type(shared) is bool:policy=shared
        prepared=[directory/'prepared',directory];status=directory/'run-status.json'
        if status.is_file():
            value=json.loads(status.read_text('utf8')).get('prepared_directory')
            if value:prepared.insert(0,Path(value) if Path(value).is_absolute() else directory/value)
        for candidate in prepared:
            proof=candidate/'prepared-proof.json'
            if not proof.is_file():continue
            data=json.loads(proof.read_text('utf8'));model=self.prepared_surface_model(candidate);policy=self.prepared_shared_entry_policy(candidate,self.current_project_id())
            if data.get('primary_provider') in {'Google','Esri'}:provider=data['primary_provider']
            break
        model=model or ('IMPORTED' if self.is_generic_project() else 'VISION');self.surface_model.blockSignals(True);self.surface_model.setCurrentIndex(self.surface_model.findData(model));self.surface_model.blockSignals(False);self._surface_preferences[self.project_choice.currentData()]=model;self.update_surface_model_ui()
        self.allow_shared_boundary_entry.blockSignals(True);self.allow_shared_boundary_entry.setChecked(self.current_project_id()=='Plan' if policy is None else policy);self.allow_shared_boundary_entry.blockSignals(False)
        if provider and not self.is_generic_project():self.primary_source.setCurrentIndex(self.primary_source.findData(provider))
        self._update_project_controls()
    def worker_python(self):
        if Path(sys.executable).name.lower() in ('python.exe','python3.exe','python'):return sys.executable
        choices=[Path(os.environ.get('OSGEO4W_ROOT',''))/'bin/python.exe',Path(QgsApplication.prefixPath()).parents[1]/'bin/python.exe'];return str(next(p for p in choices if p.is_file()))
    def run(self,mode):
        if self.process and self.process.state()!=QProcess.NotRunning:return
        if self._generic_blocking_issues:QMessageBox.warning(self,'项目输入尚未就绪','请先在“导入与配置”补充以下输入：\n'+'\n'.join(str(x) for x in self._generic_blocking_issues));return
        if self.manual_editor and self.manual_editor.state!='CLOSED':self.manual_editor.show();self.manual_editor.raise_();return
        if mode=='ALL' and self._manual_revision_directory:self.status.setText('人工修订已选定，请生成修订网络后点击“求解成本与长度”。');return
        if not self.accept.isChecked():QMessageBox.information(self,'研究口径','请先确认研究边界口径，或只打开已有任务核对。');return
        from cad2gis.design.multisource_routing_job import resolve_manifest
        try:
            manifest=resolve_manifest(self.manifest.text());prepared=None
            if mode=='SOLVE' and self.output:
                prepared=Path(self.result.get('prepared_directory') or self.output/'prepared')
            if mode=='SOLVE' and (not prepared or not (prepared/'prepared-proof.json').exists()):raise ValueError('请先生成通行网络，或打开已完成准备的任务。')
            if manifest['project_id']!=self.current_project_id():raise ValueError('项目清单与所选项目不一致，请重新选择。')
            generic=manifest.get('solver_kind')=='GENERIC'
            surface_model=self.prepared_surface_model(prepared) if prepared else ('IMPORTED' if generic else self.surface_model.currentData())
            shared_policy=self.prepared_shared_entry_policy(prepared,self.current_project_id()) if prepared else self.allow_shared_boundary_entry.isChecked()
            if prepared and shared_policy!=self.allow_shared_boundary_entry.isChecked():raise ValueError('共边规则已更改，请先重新生成参考面')
            self.output=Path(self.outdir.text()).expanduser()/(manifest['project_id']+'_'+datetime.now().strftime('%Y%m%d_%H%M%S')+'_'+uuid4().hex[:5]);self.output.mkdir(parents=True)
            request={'survey_manifest':str(Path(self.manifest.text()).resolve()),'output_directory':str(self.output.resolve()),'mode':mode,'surface_model':surface_model,'allow_shared_boundary_entry':shared_policy,'accepted_research_assumptions':True}
            if not generic:request['primary_provider']=self.primary_source.currentData()
            if mode in {'PREPARE','ALL'} and surface_model=='VISION' and not self._manual_revision_directory:request['dependency_config']={'model_python':self.model_python.text(),'models':{'BUILDING':{'path':self.building_model.text()},'ROAD':{'path':self.road_model.text()}}}
            if prepared:request['prepared_directory']=str(prepared)
            if mode=='PREPARE' and self._manual_revision_directory:request['manual_revision_directory']=str(self._manual_revision_directory)
            path=self.output/'request.json';path.write_text(json.dumps(request,ensure_ascii=False,indent=2),'utf8');self.result={};self.progress.setValue(0);self._buffer=''
            self.process=QProcess(self);self.process.setProcessChannelMode(QProcess.MergedChannels);self.process.readyReadStandardOutput.connect(self.read_events);self.process.finished.connect(self.finished);self.process.start(self.worker_python(),[str(self.runtime/'multisource_runtime/multisource_worker.py'),str(path),str(self.runtime)])
            if not self.process.waitForStarted(3000):raise RuntimeError('任务进程未启动，请检查QGIS Python。')
            for b in [self.prepare,self.solve,self.all,self.saved,self.reference,self.manual]:b.setEnabled(False)
            self.project_choice.setEnabled(False)
            self.primary_source.setEnabled(False)
            self.surface_model.setEnabled(False)
            self.allow_shared_boundary_entry.setEnabled(False)
            self._update_project_controls()
            self.cancel.setEnabled(True);self.timer.start();self.status.setText('正在启动多源设计任务')
        except Exception as e:QMessageBox.warning(self,'不能开始任务',str(e))
    def read_events(self):
        self._buffer+=bytes(self.process.readAllStandardOutput()).decode('utf8','replace')
        while '\n' in self._buffer:
            line,self._buffer=self._buffer.split('\n',1)
            try:event=json.loads(line)
            except ValueError:
                if line.strip():self.detail.setPlainText(line[-1400:])
                continue
            value=event.get('percent',event.get('progress'))
            if type(value) in (int,float):self.progress.setValue(max(0,min(100,int(value))))
            if event.get('label'):self.status.setText(event['label'])
            if event.get('reason'):self.detail.setPlainText(str(event['reason']))
        self.refresh_state()
    def refresh_state(self):
        if not self.output:return
        try:
            timing=self.output/'stage-timings.json';rows=json.loads(timing.read_text('utf8')) if timing.exists() else [];rows=rows.get('stages',rows.get('records',[])) if isinstance(rows,dict) else rows;self.timings.setRowCount(len(rows))
            for i,row in enumerate(rows):
                values=[row.get('label',row.get('phase',row.get('stage',''))),row.get('status',''),round(row.get('elapsed_seconds',row.get('elapsed_s',0)),3),row.get('execution',row.get('cache_status','本轮运行'))]
                for j,v in enumerate(values):self.timings.setItem(i,j,QTableWidgetItem(str(v)))
            status_path=self.output/'run-status.json'
            if status_path.exists():
                self.result=json.loads(status_path.read_text('utf8'));state=self.result.get('status','');text={'PREPARED':'通行面已生成，可加载核对并继续求解。','COMPLETE':'本轮流程已完成，请核对成果与待确认项。','BLOCKED_GEOMETRY':'存在几何阻塞，未发布双方案；可加载待核层定位。','FAILED':'本次任务未完成，请查看阶段日志。','CANCELLED':'本次任务已取消。'}.get(state)
                if text:self.status.setText(text)
                value=100 if state in {'COMPLETE','PREPARED'} else self.result.get('percent',self.result.get('progress'))
                if type(value) in (int,float):self.progress.setValue(max(0,min(100,int(value))))
                if self.result.get('reason'):self.detail.setPlainText(str(self.result['reason']))
            summary=self.output/'multisource-result.json'
            if summary.exists():
                data=json.loads(summary.read_text('utf8'));self.metrics.setRowCount(len(data.get('metrics',[])))
                for i,row in enumerate(data.get('metrics',[])):
                    for j,v in enumerate(row[:3]):self.metrics.setItem(i,j,QTableWidgetItem(str(v)))
        except (OSError,ValueError,TypeError):pass
    def finished(self,*_):
        self.read_events();self.refresh_state();self.timer.stop();self.cancel.setEnabled(False)
        for b in [self.prepare,self.solve,self.all,self.saved,self.reference,self.manual]:b.setEnabled(True)
        if self._manual_revision_directory:self.all.setEnabled(False)
        self.project_choice.setEnabled(True)
        self.primary_source.setEnabled(True)
        self.surface_model.setEnabled(True)
        self.allow_shared_boundary_entry.setEnabled(True)
        self._update_project_controls()
    def cancel_job(self):
        if self.output and self.process and self.process.state()!=QProcess.NotRunning:(self.output/'cancel.request').write_text('USER_CANCEL','utf8');self.cancel.setEnabled(False);self.status.setText('正在停止本次任务')
    def choose_saved(self):
        path=QFileDialog.getExistingDirectory(self,'打开已有任务',self.outdir.text())
        if path:
            selected=Path(path);manifest=selected/'survey-manifest.source.json'
            if manifest.exists():
                pid=json.loads(manifest.read_text('utf8')).get('project_id');index=self.project_choice.findData(pid)
                if index>=0:self.project_choice.setCurrentIndex(index)
            self.restore_source(selected);self.output=selected;self.refresh_state()
    def open_reference(self):
        index=Path(self.current_manifest()).parent/'latest-delivery.json' if self.is_generic_project() else self.plugin_root/'surveys/multisource'/self.current_project_id()/'latest-delivery.json'
        try:
            path=Path(json.loads(index.read_text('utf8'))['directory'])
            from cad2gis.design.multisource_routing_job import verify_native_export
            verify_native_export(path,require_results=False)
            self.restore_source(path);self.output=path;self.refresh_state()
        except (OSError,ValueError,KeyError) as error:QMessageBox.information(self,'核验成果不可用','请用打开已有任务选择本机成果目录。\n'+str(error))
    def load_project(self,kind):
        if not self.output:return
        path=self.output/('通行网络与待核项.qgz' if kind=='surfaces' else f'候选_{self.mode.currentData()}.qgz')
        if not path.exists():QMessageBox.information(self,'暂无成果','本轮尚未生成这项原生工程，请查看阶段状态。');return
        from cad2gis.design.multisource_routing_job import verify_native_export
        try:verify_native_export(self.output,require_results=kind=='results')
        except (ValueError,OSError) as error:QMessageBox.warning(self,'成果尚未核验','工程或配套数据与本轮导出证明不一致。\n'+str(error));return
        source=QgsProject()
        if not source.read(str(path)):QMessageBox.warning(self,'无法加载','工程读取失败。');return
        project=QgsProject.instance();group=project.layerTreeRoot().insertGroup(0,'FiberWeave 多源研究 · '+self.current_project_id()+' · '+kind)
        if self.is_generic_project():
            def clone_tree(origin,destination):
                for node in origin.children():
                    if isinstance(node,QgsLayerTreeGroup):
                        child=destination.addGroup(node.name());child.setExpanded(node.isExpanded())
                        child.setItemVisibilityChecked(node.itemVisibilityChecked());clone_tree(node,child)
                    else:
                        layer=node.layer().clone();project.addMapLayer(layer,False)
                        child=destination.addLayer(layer);child.setExpanded(node.isExpanded());child.setItemVisibilityChecked(node.itemVisibilityChecked())
            clone_tree(source.layerTreeRoot(),group)
        else:
            for node in source.layerTreeRoot().findLayers():
                layer=node.layer().clone();project.addMapLayer(layer,False);group.addLayer(layer).setItemVisibilityChecked(node.itemVisibilityChecked())
        extent=source.viewSettings().defaultViewExtent();target=self.wb.canvas.mapSettings().destinationCrs();origin=extent.crs() if extent.crs().isValid() else source.crs();view=QgsCoordinateTransform(origin,target,project).transformBoundingBox(QgsRectangle(extent)) if origin!=target else QgsRectangle(extent);self.wb.canvas.setExtent(view);self.wb.canvas.refresh();source.clear()
    def report(self):
        if self.output:
            path=next((self.output/n for n in ['打开查看_多源设计与阶段耗时.html','研究假设审查.html'] if (self.output/n).exists()),None)
            if path:QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        elif self._input_report and Path(self._input_report).is_file():QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._input_report)))
    def open_manual_editor(self):
        if self.process and self.process.state()!=QProcess.NotRunning:return
        if self.manual_editor and self.manual_editor.state!='CLOSED':self.manual_editor.show();self.manual_editor.raise_();return
        if not self.output:QMessageBox.information(self,'暂无地面','请先生成通行面，或打开已有任务。');return
        prepared=Path(self.result.get('prepared_directory') or self.output/'prepared')
        if not (prepared/'design-surfaces.json').is_file():QMessageBox.information(self,'暂无地面','当前任务没有可修订的地面快照。');return
        from .manual_surface import ManualSurfacePanel
        work=Path(self.outdir.text()).expanduser()/('manual-'+self.current_project_id()+'-'+uuid4().hex[:12])
        self.manual_editor=ManualSurfacePanel(self,prepared,work);self.set_manual_active(True);self.manual_editor.show();self.manual_editor.start()
    def set_manual_active(self,active):
        for widget in [self.prepare,self.solve,self.all,self.saved,self.reference,self.project_choice,self.primary_source,self.surface_model,self.allow_shared_boundary_entry,self.manifest,self.model_python,self.building_model,self.road_model,self.accept]:widget.setEnabled(not active)
        if self._manual_revision_directory:self.all.setEnabled(False)
        self.manual.setText('返回人工修订' if active else '开始人工修订')
        for widget in [self.new_project,self.configure_project,self.open_project]:widget.setEnabled(not active)
        if not active:self._update_project_controls()
    def prepare_manual_revision(self,directory):
        self._manual_revision_directory=Path(directory);self.status.setText('复核通过，正在生成修订网络后供求解。');self.run('PREPARE')
    def dispose(self):
        if self.manual_editor:self.manual_editor.discard()
        self.cancel_job();self.timer.stop()
        # The worker owns and cancels its own child process tree after the marker.
        if self.process and self.process.state()!=QProcess.NotRunning:self.process.waitForFinished(4000)
