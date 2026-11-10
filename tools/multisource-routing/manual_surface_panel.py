"""Native editing of private surface snapshots, followed by asynchronous review."""
from pathlib import Path
from uuid import uuid4
from hashlib import sha256
import json

from qgis.PyQt import sip
from qgis.PyQt.QtCore import Qt,QProcess,QVariant
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (QDialog,QVBoxLayout,QHBoxLayout,QLabel,QComboBox,
    QPushButton,QListWidget,QListWidgetItem,QScrollArea,QWidget,QCheckBox,QLineEdit)
from qgis.core import (QgsProject,QgsVectorLayer,QgsField,QgsFeature,QgsGeometry,
    QgsDefaultValue,QgsCoordinateTransform,QgsCoordinateReferenceSystem,QgsJsonUtils,Qgis,QgsWkbTypes)
from .adaptive_layout import FlowLayout
from .theme import apply_theme
from .manual_selection_style import apply_manual_edit_style


class ManualSurfacePanel(QDialog):
    TYPES=[('BUILDING','建筑面','#e6aa34'),('ROAD','道路面','#718eae'),
           ('OPEN_GROUND','空地面','#37bba0'),('ADD','补充通道线','#198fea'),
           ('BLOCK','禁用通道线','#e34c4c')]
    FIELDS=['CODE','review_class','action','owner_code','group_id','subtype','note']
    MESSAGES={
        'FIXED_IMB_NOT_COVERED':'建筑面未覆盖固定入户点',
        'FOREIGN_FIXED_PBO_INTRUSION_INCREASE':'建筑面扩大了对其他建筑固定分纤点的侵入',
        'PARTITION_MUST_COVER_COMPLETE_EDITABLE_STUDY_DOMAIN':'修订面之间存在缺口，请补齐原有可编辑范围',
        'PARTITION_CLASS_OVERLAP':'不同地面类型互相重叠',
        'BUILDING_OVERLAP':'建筑面互相重叠',
        'VALID_NONEMPTY_POLYGON_REQUIRED':'面几何为空或无效',
        'SURFACE_OUTSIDE_STUDY_SCOPE':'修订面超出研究范围',
        'ACTIVE_UNKNOWN_IS_READONLY_PREPARE_POLICY_REQUIRED':'原未知区域仍为只读，不能直接改为空地',
        'OWNED_BUILDING_MUST_KEEP_FIXED_IMB_CODE':'建筑所属编号必须对应原固定入户点',
        'MODIFIED_BUILDING_MUST_BE_SINGLE_CONNECTED_POLYGON':'建筑面必须为单个连通面',
        'MISSING_FIXED_IMB_BUILDING_FROM_FULL_SNAPSHOT':'原有建筑面缺失，请保留固定入户建筑',
        'MISSING_EXISTING_OTHER_ROOF_FROM_FULL_SNAPSHOT':'原有其他屋面缺失',
        'ADD_PASSES_BUILDING_INTERIOR':'补充通道穿过建筑内部',
        'ADD_OUTSIDE_ADMITTED_PUBLIC_OR_EXACT_SHARED_BOUNDARY':'补充通道超出允许空地或共边',
        'ADD_FAILS_EXISTING_1M_SHORT_NORMAL_ROAD_RULE':'通道不满足道路一米、短距、近垂直规则',
        'ADD_CONFLICTS_WITH_BLOCK':'补充通道与禁用通道冲突',
        'ADD_ITSELF_EXCEEDS_GROUP_ENTRY_QUOTA':'同一组团的新增入口超过允许数量',
        'SHARED_BOUNDARY_GROUP_REQUIRED':'共边通道需要填写组团编号',
        'PASSAGE_OUTSIDE_STUDY_SCOPE':'通道线超出研究范围',
        'UPSTREAM_BLOCK_REQUIRES_FORMAL_REVALIDATION':'原基线仍有证据或授权待核，不能进入求解',
        'FRESH_ADMISSION':'新地面准入仍有待核项',
        'UNIQUE_STABLE_CODE_REQUIRED':'对象编号必须非空且不能重复'}

    def __init__(self,owner,input_directory,work_directory,backend_script=None):
        super().__init__(owner.wb.iface.mainWindow(),Qt.Window|Qt.WindowMinimizeButtonHint|Qt.WindowMaximizeButtonHint|Qt.WindowCloseButtonHint)
        apply_theme(self)
        self.owner=owner;self.iface=owner.wb.iface;self.canvas=owner.wb.canvas;self.project=QgsProject.instance()
        self.input_directory=Path(input_directory).resolve();self.work_directory=Path(work_directory).resolve()
        preview=self.input_directory/'design-surfaces-review-required.json'
        self._pending_preview_file=preview if preview.is_file() else None;self._pending_preview_sha256=sha256(preview.read_bytes()).hexdigest() if self._pending_preview_file else None
        self.backend_script=Path(backend_script or owner.runtime/'multisource_runtime/manual_surface_review.py')
        self.layers={};self._layer_ids=set();self._layers_missing=False;self.group=None;self.process=None;self.state='NEW';self.solve_ready=False;self.revision_directory=None
        self._generation=0;self._submitted_generation=0;self._loading=False;self._previous_layer=self.iface.activeLayer();self._previous_tool=self.canvas.mapTool();self._editing_tool=None
        self.setWindowTitle('FiberWeave · 人工修订地面与通道');self.setMinimumSize(380,300);self.resize(700,590)
        outer=QVBoxLayout(self);scroll=QScrollArea();scroll.setWidgetResizable(True);body=QWidget();layout=QVBoxLayout(body);scroll.setWidget(body);outer.addWidget(scroll)
        text=QLabel('在专用图层中修订建筑、道路、空地，或补画 ADD / BLOCK 通道线。建筑新面请填写所属 owner_code；通道可填写 group_id。固定点与室内线保持原样。关闭或放弃会移除本次编辑图层，不改原成果。');text.setWordWrap(True);layout.addWidget(text)
        self.kind=QComboBox()
        for key,label,_ in self.TYPES:self.kind.addItem(label,key)
        layout.addWidget(self.kind);row=FlowLayout()
        self.select=QPushButton('选择对象');self.nodes=QPushButton('节点编辑');self.draw=QPushButton('补画');self.delete=QPushButton('删除所选');self.undo=QPushButton('撤销')
        for button in [self.select,self.nodes,self.draw,self.delete,self.undo]:row.addWidget(button)
        layout.addLayout(row);self.status=QLabel('正在准备独立编辑快照');self.status.setWordWrap(True);layout.addWidget(self.status)
        self.issues=QListWidget();self.issues.setMinimumHeight(110);self.issues.setWordWrap(True);layout.addWidget(self.issues,1)
        self.auto_open=QCheckBox('空地随建筑/道路自动更新');self.auto_open.setChecked(True);layout.addWidget(self.auto_open)
        auto_hint=QLabel('改建筑/道路后空地自动补齐，既有未知区保留；取消后需手工保证分区完整。');auto_hint.setWordWrap(True);layout.addWidget(auto_hint)
        self.accept_research=QCheckBox('我已按影像核对，接受这些边界\n作为研究草案（非实测）');self.accept_research.setAccessibleName('我已按影像核对，接受这些边界作为研究草案（非实测）');layout.addWidget(self.accept_research)
        row=QHBoxLayout();row.addWidget(QLabel('修订说明'));self.review_note=QLineEdit('按影像核对，接受本次人工修订边界为非实测研究草案。');self.review_note.setPlaceholderText('简述核对依据或本次修订（接受草案时必填）');row.addWidget(self.review_note,1);layout.addLayout(row)
        hint=QLabel('缺少墙脚等研究证据时，可在人工核对后接受研究边界；固定点、道路和入口数量仍需通过检查。');hint.setWordWrap(True);layout.addWidget(hint)
        row=FlowLayout();self.review=QPushButton('复核修订');self.apply=QPushButton('生成修订网络');self.abandon=QPushButton('放弃并关闭')
        for button in [self.review,self.apply,self.abandon]:row.addWidget(button)
        layout.addLayout(row);self.apply.setEnabled(False)
        self.kind.currentIndexChanged.connect(self.activate_layer);self.select.clicked.connect(lambda:self.native_action('actionSelectRectangle'));self.nodes.clicked.connect(lambda:self.native_action('actionVertexToolActiveLayer'));self.draw.clicked.connect(lambda:self.native_action('actionAddFeature'))
        self.delete.clicked.connect(self.delete_selected);self.undo.clicked.connect(self.undo_edit);self.review.clicked.connect(self.validate);self.apply.clicked.connect(self.prepare_revision);self.abandon.clicked.connect(self.discard);self.issues.itemDoubleClicked.connect(self.locate_issue)
        self.accept_research.toggled.connect(self._changed);self.review_note.textChanged.connect(self._changed)
        self.auto_open.toggled.connect(self._changed)
        self._set_state('NEW')
        self.project.layersRemoved.connect(self._layers_removed)

    def _set_state(self,state,text=None):
        self.state=state
        editing=state in {'EDITING','VALIDATED'}
        for widget in [self.kind,self.select,self.nodes,self.draw,self.delete,self.undo,self.review,self.accept_research,self.review_note,self.auto_open]:widget.setEnabled(editing)
        self.apply.setEnabled(state=='VALIDATED')
        if text:self.status.setText(text)

    def start(self):
        if self.state!='NEW':return
        self.work_directory.mkdir(parents=True,exist_ok=True);directory=self.work_directory/'export';directory.mkdir(exist_ok=True)
        self.surface_file=directory/'surface-edits.geojson';self.passage_file=directory/'passage-edits.geojson'
        self._launch('EXPORT',directory,self.surface_file,self.passage_file)

    def _launch(self,action,directory,surfaces,passages):
        if not self.backend_script.is_file():self._set_state('ERROR','人工复核模块缺失，请更新完整代码包。');return
        try:analysis_crs=self._project_analysis_crs()
        except (OSError,ValueError,TypeError) as error:self._set_state('ERROR','工程分析坐标无效：'+str(error));return
        request={'action':action,'project_id':self.owner.current_project_id(),
                 'metric_crs':analysis_crs,'analysis_crs':analysis_crs,
                 'input_directory':str(self.input_directory),'output_directory':str(directory),
                 'surface_edits_file':str(surfaces),'passage_edits_file':str(passages)}
        if self._pending_preview_file:request.update(pending_preview_file=str(self._pending_preview_file),pending_preview_sha256=self._pending_preview_sha256)
        if action=='VALIDATE' and self.accept_research.isChecked():request.update(accepted_manual_research_geometry=True,review_note=self.review_note.text().strip())
        path=directory/'request.json';path.write_text(json.dumps(request,ensure_ascii=False,indent=2),'utf8')
        self._action=action;self._attempt=directory;self._stdout='';self.process=QProcess(self);self.process.setProcessChannelMode(QProcess.MergedChannels)
        self.process.readyReadStandardOutput.connect(self._read_output);self.process.finished.connect(self._finished);self.process.errorOccurred.connect(self._process_error)
        self._set_state('EXPORTING' if action=='EXPORT' else 'VALIDATING','正在生成私有编辑快照…' if action=='EXPORT' else '正在异步复核修订；通过后仍需生成修订网络。')
        self.process.start(self.owner.worker_python(),['-B',str(self.backend_script),str(path)])

    def _read_output(self):
        self._stdout+=bytes(self.process.readAllStandardOutput()).decode('utf8','replace')

    def _process_error(self,error):
        if self.state=='CLOSED' or self._layers_missing:return
        if error==QProcess.FailedToStart:self._set_state('EDITING' if self.layers else 'ERROR','复核进程未启动：'+self.process.errorString())

    def _finished(self,code,*_):
        if self.state=='CLOSED' or self._layers_missing:return
        self._read_output();data={}
        for line in reversed(self._stdout.splitlines()):
            try:
                candidate=json.loads(line)
                if isinstance(candidate,dict):data=candidate;break
            except ValueError:pass
        if self._action=='EXPORT':
            try:
                if code!=0:raise ValueError(data.get('reason') or self._stdout[-1200:] or '快照导出失败')
                self.load_snapshot(json.loads(self.surface_file.read_text('utf8')),json.loads(self.passage_file.read_text('utf8')))
            except (OSError,ValueError,TypeError) as error:self._set_state('ERROR','不能开始人工修订：'+str(error))
            return
        proof=self._attempt/'revision-proof.json'
        if proof.is_file():
            try:data=json.loads(proof.read_text('utf8'))
            except (OSError,ValueError):pass
        if self._generation!=self._submitted_generation:
            self._set_state('EDITING','复核期间图形或属性已变化，请重新复核。');return
        self.issues.clear()
        for issue in data.get('issues',[]):
            raw=str(issue.get('message',issue.get('reason','待核问题')));key,separator,detail=raw.partition(':');message=self.MESSAGES.get(key,key)+(('：'+detail) if separator else '')
            item=QListWidgetItem((str(issue['CODE'])+' · ' if issue.get('CODE') else '')+message);item.setToolTip(raw);item.setData(Qt.UserRole,issue);self.issues.addItem(item)
        if code==0 and data.get('status')=='VALIDATED_REVISION_AWAITING_PREPARE' and data.get('solve_ready') is False and proof.is_file():
            self.revision_directory=self._attempt;self._set_state('VALIDATED','复核通过，生成修订网络后求解。当前修订尚未进入求解图。')
        else:self._set_state('EDITING','修订未通过复核，请双击问题定位并继续修改。'+(' '+self._stdout[-500:] if not self.issues.count() else ''))

    def _project_analysis_crs(self):
        source=json.loads((self.input_directory/'design-surfaces.json').read_text('utf-8-sig'))
        value=source.get('metric_crs') or source.get('analysis_crs') or source.get('crs') or 'EPSG:32629'
        if isinstance(value,dict):value=value.get('properties',{}).get('name')
        frame=QgsCoordinateReferenceSystem(value)
        if not frame.isValid() or frame.isGeographic() or frame.mapUnits()!=Qgis.DistanceUnit.Meters:
            raise ValueError('MANUAL_ANALYSIS_CRS_REQUIRES_PROJECTED_METRES')
        return frame.authid() or frame.toWkt()

    def load_snapshot(self,surfaces,passages):
        if self.layers:raise ValueError('编辑快照已加载')
        crs=surfaces.get('crs',{});crs=crs if isinstance(crs,str) else crs.get('properties',{}).get('name',self._project_analysis_crs())
        frame=QgsCoordinateReferenceSystem(crs)
        passage_crs=passages.get('crs',crs);passage_crs=passage_crs if isinstance(passage_crs,str) else passage_crs.get('properties',{}).get('name')
        if frame!=QgsCoordinateReferenceSystem(self._project_analysis_crs()) or frame!=QgsCoordinateReferenceSystem(passage_crs):
            raise ValueError('MANUAL_SNAPSHOT_PROJECT_ANALYSIS_CRS_MISMATCH')
        self._editable_domain=self._capture_editable_domain(surfaces)
        self._loading=True;self.group=self.project.layerTreeRoot().insertGroup(0,'FiberWeave 人工修订 · '+self.owner.current_project_id())
        for key,label,color in self.TYPES:
            layer=QgsVectorLayer('MultiLineString' if key in {'ADD','BLOCK'} else 'MultiPolygon','人工修订 · '+label,'memory');layer.setCrs(frame)
            layer.dataProvider().addAttributes([QgsField(field,QVariant.String) for field in self.FIELDS]);layer.updateFields()
            review_class='PASSAGE' if key in {'ADD','BLOCK'} else key;action=key if review_class=='PASSAGE' else 'REPLACE'
            for field,value in [('review_class',review_class),('action',action)]:layer.setDefaultValueDefinition(layer.fields().indexFromName(field),QgsDefaultValue("'"+value+"'"))
            layer.setDefaultValueDefinition(0,QgsDefaultValue("'MANUAL-' || uuid()"));features=[]
            for source in (passages if review_class=='PASSAGE' else surfaces).get('features',[]):
                props=source.get('properties',{})
                if props.get('review_class')!=review_class or (review_class=='PASSAGE' and props.get('action')!=action):continue
                feature=QgsFeature(layer.fields());feature.setGeometry(QgsJsonUtils.geometryFromGeoJson(json.dumps(source['geometry'])))
                feature.setAttributes([str(props.get(field,'') or '') for field in self.FIELDS]);features.append(feature)
            layer.dataProvider().addFeatures(features);layer.updateExtents();apply_manual_edit_style(layer,color)
            self.project.addMapLayer(layer,False);self.group.addLayer(layer);self.layers[key]=layer;self._layer_ids.add(layer.id());layer.startEditing()
            layer.featureAdded.connect(lambda fid,k=key:self._new_feature(k,fid))
            for signal in [layer.featureAdded,layer.featureDeleted,layer.geometryChanged,layer.attributeValueChanged]:signal.connect(self._changed)
        self._loading=False;message='选择类型后使用原生节点编辑或补画工具；复核前可删除及撤销。'
        if self._pending_preview_file:message='当前使用待核几何参考；可在人工核对后接受研究边界，仍需通过几何检查。'+message
        self._set_state('EDITING',message);self.activate_layer()

    def _new_feature(self,key,fid):
        layer=self.layers[key];feature=layer.getFeature(fid)
        if not feature['CODE']:layer.changeAttributeValue(fid,0,'MANUAL-'+uuid4().hex)

    def _changed(self,*_):
        if self._loading:return
        self._generation+=1
        if self.state=='VALIDATED':self.revision_directory=None;self._set_state('EDITING','图形或属性已变化，请重新复核后生成修订网络。')

    def _layers_removed(self,ids):
        if self.state=='CLOSED' or not self._layer_ids.intersection(ids):return
        self._layers_missing=True;self.revision_directory=None;self._set_state('ERROR','本次编辑图层已被移除。请放弃后重新开始，原成果保持不变。')
        if self.process and self.process.state()!=QProcess.NotRunning:self.process.kill()

    def activate_layer(self,*_):
        layer=self.layers.get(self.kind.currentData())
        if layer:self.iface.setActiveLayer(layer)

    def native_action(self,name):
        if self.state not in {'EDITING','VALIDATED'}:return
        self.activate_layer();action=getattr(self.iface,name)()
        if action:action.trigger();self._editing_tool=self.canvas.mapTool()

    def delete_selected(self):
        layer=self.layers.get(self.kind.currentData())
        if not layer or not layer.selectedFeatureIds():return
        layer.beginEditCommand('删除人工修订对象')
        for fid in layer.selectedFeatureIds():layer.deleteFeature(fid)
        layer.endEditCommand();layer.triggerRepaint()

    def undo_edit(self):
        layer=self.layers.get(self.kind.currentData())
        if layer:layer.undoStack().undo();layer.triggerRepaint()

    def write_snapshot(self,directory):
        directory=Path(directory);directory.mkdir(parents=True,exist_ok=True)
        surfaces=[];passages=[]
        for key,layer in self.layers.items():
            for feature in layer.getFeatures():
                props={field:str(feature[field] or '') for field in self.FIELDS};props['review_class']='PASSAGE' if key in {'ADD','BLOCK'} else key;props['action']=key if key in {'ADD','BLOCK'} else 'REPLACE'
                record={'type':'Feature','properties':props,'geometry':json.loads(feature.geometry().asJson())};(passages if key in {'ADD','BLOCK'} else surfaces).append(record)
        paths=[]
        for name,features in [('surface-edits.geojson',surfaces),('passage-edits.geojson',passages)]:
            frame=next(iter(self.layers.values())).crs();path=directory/name;path.write_text(json.dumps({'type':'FeatureCollection','crs':{'type':'name','properties':{'name':frame.authid() or frame.toWkt()}},'features':features},ensure_ascii=False,indent=2),'utf8');paths.append(path)
        return paths

    @staticmethod
    def _union(geometries):
        geometries=[geometry for geometry in geometries if not geometry.isNull() and not geometry.isEmpty()]
        if not geometries:return QgsGeometry()
        result=QgsGeometry.unaryUnion(geometries)
        if result.isNull():raise ValueError(result.lastError() or '面几何无法合并')
        return result

    def _capture_editable_domain(self,surfaces):
        # Freeze the original editable domain, including legacy unreviewed gaps.
        # Current three-class snapshots cover scope minus active unknown.
        domain=self._union([QgsJsonUtils.geometryFromGeoJson(json.dumps(feature['geometry'])) for feature in surfaces.get('features',[])])
        path=self._pending_preview_file or self.input_directory/'design-surfaces.json';data=path.read_bytes()
        if self._pending_preview_file and sha256(data).hexdigest()!=self._pending_preview_sha256:raise ValueError('待核预览已变化，请重新打开人工修订。')
        source=json.loads(data);admission_path=self.input_directory/'admission.json';admission=json.loads(admission_path.read_text('utf8')) if admission_path.is_file() else {}
        scope=self._union([QgsJsonUtils.geometryFromGeoJson(json.dumps(feature['geometry'])) for feature in source.get('layers',{}).get('design_scope',[])])
        if not scope.isNull():domain=domain.intersection(scope)
        unknown=[]
        for container in [source,admission,source.get('layers',{}),admission.get('layers',{})]:
            for key in ['unknown_ground','unconfirmed_ground']:unknown.extend(container.get(key,[]))
        unknown=self._union([QgsJsonUtils.geometryFromGeoJson(json.dumps(feature['geometry'])) for feature in unknown])
        if not unknown.isNull():domain=domain.difference(unknown)
        return domain

    def update_open_ground(self):
        try:
            source_faces=[feature.geometry() for key in ['BUILDING','ROAD'] for feature in self.layers[key].getFeatures()]
            if any(not geometry.isGeosValid() for geometry in source_faces):raise ValueError('建筑或道路面无效')
            obstacles=self._union(source_faces)
            geometry=self._editable_domain.difference(obstacles) if not obstacles.isNull() else QgsGeometry(self._editable_domain)
            if geometry.isNull() and not self._editable_domain.isNull():raise ValueError(geometry.lastError() or '空地差集失败')
            geometry=self._valid_open_polygon(geometry)
            layer=self.layers['OPEN_GROUND'];previous=list(layer.getFeatures());old=self._union([feature.geometry() for feature in previous])
            if (old.isNull() and geometry.isEmpty()) or old.isGeosEqual(geometry):return True
            layer.beginEditCommand('空地随建筑/道路更新')
            for feature in previous:layer.deleteFeature(feature.id())
            if not geometry.isEmpty():
                geometry.convertToMultiType();feature=QgsFeature(layer.fields());feature.setGeometry(geometry)
                code=previous[0]['CODE'] if previous and previous[0]['CODE'] else 'OPEN_GROUND:AUTO:'+uuid4().hex[:12]
                values={'CODE':code,'review_class':'OPEN_GROUND','action':'REPLACE','note':'随当前建筑/道路自动补齐，保留既有未知区。'};feature.setAttributes([values.get(field,'') for field in self.FIELDS])
                if not layer.addFeature(feature):layer.destroyEditCommand();raise ValueError('不能更新空地编辑层')
            layer.endEditCommand();layer.triggerRepaint();return True
        except ValueError as error:
            self._set_state('EDITING','空地自动更新失败，请修复建筑/道路几何，或取消自动更新后复核定位：'+str(error));return False

    @staticmethod
    def _valid_open_polygon(geometry):
        if geometry.isEmpty():return geometry
        # Validate the coordinates that GeoJSON will actually persist. Overlay
        # roundoff can create zero-area linework in a derived OPEN face.
        serialized=QgsJsonUtils.geometryFromGeoJson(geometry.asJson(17))
        if serialized.isGeosValid():return serialized
        pending=[serialized.makeValid()];polygons=[]
        while pending:
            part=pending.pop()
            if part.type()==Qgis.GeometryType.Polygon:
                polygons.extend(part.asGeometryCollection() if part.isMultipart() else [part])
            elif QgsWkbTypes.flatType(part.wkbType())==QgsWkbTypes.GeometryCollection:pending.extend(part.asGeometryCollection())
        if not polygons:raise ValueError('空地差集未产生有效面')
        result=QgsGeometry.collectGeometry(polygons) if len(polygons)>1 else polygons[0]
        result=QgsJsonUtils.geometryFromGeoJson(result.asJson(17))
        if not result.isGeosValid() or abs(result.area()-serialized.area())>1e-6:raise ValueError('空地差集拓扑异常，请人工检查')
        return result

    def validate(self):
        if self.state not in {'EDITING','VALIDATED'}:return
        if self.accept_research.isChecked() and not self.review_note.text().strip():self._set_state('EDITING','接受研究草案前，请填写简短修订说明。');return
        if self.auto_open.isChecked() and not self.update_open_ground():return
        directory=self.work_directory/('revision-'+uuid4().hex[:12]);surfaces,passages=self.write_snapshot(directory);self._submitted_generation=self._generation;self.revision_directory=None;self.issues.clear();self._launch('VALIDATE',directory,surfaces,passages)

    def locate_issue(self,item):
        issue=item.data(Qt.UserRole);code=issue.get('CODE');extent=None;origin=None
        for layer in self.layers.values():
            ids=[feature.id() for feature in layer.getFeatures() if feature['CODE']==code];layer.selectByIds(ids)
            if ids:self.iface.setActiveLayer(layer);extent=layer.boundingBoxOfSelected();origin=layer.crs()
        if isinstance(issue.get('geometry'),dict):
            geometry=QgsJsonUtils.geometryFromGeoJson(json.dumps(issue['geometry']))
            if not geometry.isNull() and not geometry.isEmpty():extent=geometry.boundingBox();origin=next(iter(self.layers.values())).crs()
        if extent is not None and not extent.isNull():
            target=self.canvas.mapSettings().destinationCrs()
            if target.isValid() and target!=origin:extent=QgsCoordinateTransform(origin,target,self.project).transformBoundingBox(extent)
            extent.grow(max(extent.width(),extent.height())*.1+1);self.canvas.setExtent(extent);self.canvas.refresh()

    def prepare_revision(self):
        if self.state!='VALIDATED' or not self.revision_directory:return
        directory=self.revision_directory;self.discard();self.owner.prepare_manual_revision(directory)

    def discard(self):
        if self.state=='CLOSED':return
        self._set_state('CLOSED')
        if self.process and self.process.state()!=QProcess.NotRunning:self.process.kill()
        if any(self.iface.activeLayer() is layer for layer in self.layers.values()):
            if self._previous_layer is not None and not sip.isdeleted(self._previous_layer) and self.project.mapLayer(self._previous_layer.id()) is not None:self.iface.setActiveLayer(self._previous_layer)
        if self._editing_tool is not None and self.canvas.mapTool() is self._editing_tool and self._previous_tool is not None and not sip.isdeleted(self._previous_tool):self.canvas.setMapTool(self._previous_tool)
        for identity in self._layer_ids:
            if self.project.mapLayer(identity) is not None:self.project.removeMapLayer(identity)
        self.layers={}
        if self.group is not None and not sip.isdeleted(self.group):
            if self.group.children():self.group.setName(self.group.name()+' · 修订已结束')
            else:self.group.parent().removeChildNode(self.group)
        self.group=None;self.project.layersRemoved.disconnect(self._layers_removed)
        if getattr(self.owner,'manual_editor',None) is self:self.owner.set_manual_active(False)
        self.hide()

    def reject(self):self.discard()
    def closeEvent(self,event):self.discard();event.accept()
