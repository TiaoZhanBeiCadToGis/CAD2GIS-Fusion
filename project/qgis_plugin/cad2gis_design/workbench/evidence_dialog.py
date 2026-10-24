"""Model-independent access to the same evidence and calibration tools."""
import json
from qgis.PyQt.QtCore import Qt, QRectF
from qgis.PyQt.QtGui import QPainter
from qgis.PyQt.QtSvg import QSvgWidget
from qgis.PyQt.QtWidgets import (QDialog,QVBoxLayout,QHBoxLayout,QFormLayout,QLabel,
    QPushButton,QComboBox,QLineEdit,QPlainTextEdit,QFileDialog,QSplitter)
from .theme import apply_theme, set_role


class EvidenceSvg(QSvgWidget):
    """QSvgWidget stretches by default; CAD evidence must preserve proportions."""
    def paintEvent(self,event):
        painter=QPainter(self)
        painter.fillRect(self.rect(),Qt.white)
        renderer=self.renderer()
        if renderer.isValid():
            size=renderer.viewBoxF().size()
            size.scale(self.width(),self.height(),Qt.KeepAspectRatio)
            bounds=QRectF((self.width()-size.width())/2,(self.height()-size.height())/2,size.width(),size.height())
            painter.setClipRect(bounds)
            renderer.render(painter,bounds)
        painter.end()


class EvidenceDialog(QDialog):
    def __init__(self,bridge,parent=None):
        super().__init__(parent);self.bridge=bridge;self.pending=None;self.calibration_id=None
        apply_theme(self)
        self.setWindowTitle('FiberWeave · 原图证据与校准');self.resize(1050,800)
        root=QVBoxLayout(self)
        self.status=QLabel('先选择工程对象；原图回放和校准均保留来源证据。');self.status.setWordWrap(True);root.addWidget(self.status)
        set_role(self.status, 'status')
        row=QHBoxLayout();self.objects=QComboBox();row.addWidget(self.objects,1)
        refresh=QPushButton('刷新选择');refresh.clicked.connect(self.refresh);row.addWidget(refresh)
        bind=QPushButton('绑定原图');bind.clicked.connect(self.bind);row.addWidget(bind);root.addLayout(row)
        buttons=QHBoxLayout()
        for label,tool in [('回放原图','source_evidence'),('长度证据','length_evidence'),('解释服务区问题','explain_review_issue')]:
            b=QPushButton(label);b.clicked.connect(lambda checked=False,t=tool:self.run_tool(t));buttons.addWidget(b)
        proposal=QPushButton('预览边界修订');proposal.clicked.connect(self.boundary);buttons.addWidget(proposal);root.addLayout(buttons)
        splitter=QSplitter(Qt.Vertical);self.svg=EvidenceSvg();self.svg.setMinimumHeight(240);self.output=QPlainTextEdit();self.output.setReadOnly(True)
        splitter.addWidget(self.svg);splitter.addWidget(self.output);root.addWidget(splitter,1)
        splitter.setSizes([340,170])
        form=QFormLayout();self.source=QLineEdit();self.target=QLineEdit();self.tolerance=QLineEdit()
        self.tolerance.setPlaceholderText('项目允许误差，米；必须明确填写')
        self.method=QComboBox();self.method.addItems(['similarity','affine'])
        self.reports=QComboBox();self.reports.addItem('尚未导入控制点报告',None)
        for name,w in [('控制点源坐标系',self.source),('目标投影坐标系',self.target),('允许误差（米）',self.tolerance),('变换方法',self.method)]:form.addRow(name,w)
        form.addRow('已导入报告',self.reports)
        root.addLayout(form)
        controls=QHBoxLayout()
        for label,callback in [('导出空白控制点表',self.template),('导入并校验控制点',self.fit),('查看校准状态',lambda:self.show_result(self.bridge.execute('calibration_status'))),('预览校准场景',self.calibrate)]:
            b=QPushButton(label);b.clicked.connect(callback);controls.addWidget(b)
        root.addLayout(controls)
        self.approve=QPushButton('批准生成独立设计场景并复核');self.approve.setEnabled(False);self.approve.clicked.connect(self.apply);root.addWidget(self.approve)
        self.refresh()
        status=self.bridge.execute('calibration_status')
        if status.get('ok'):self._reports(status.get('reports',[]))

    def _reports(self,reports):
        previous=self.reports.currentData();self.reports.clear()
        for report in reports:
            ident=report.get('report_sha256')
            self.reports.addItem(report['status']+' · '+str(ident)[:12],ident)
        if not reports:self.reports.addItem('尚未导入控制点报告',None)
        index=self.reports.findData(previous)
        if index>=0:self.reports.setCurrentIndex(index)

    def refresh(self):
        try:
            delivery,snapshot=self.bridge._current_evidence()
            from .editing import working_layers
            selected={str(f['fw_uuid']) for l in working_layers(self.bridge.project).values() for f in l.getSelectedFeatures()}
            self.objects.clear()
            rows=[r for r in snapshot['objects'] if r['id'] in selected] or snapshot['objects']
            for r in rows:self.objects.addItem(r['role']+' · '+r['code'],r['id'])
            epsg=delivery['manifest']['crs'].get('source_epsg')
            self.source.setText('EPSG:'+str(epsg) if epsg else '')
            self.target.setText(snapshot['crs'])
        except Exception as e:self.show_result({'ok':False,'error':str(e)})

    def show_result(self,result):
        if 'reports' in result:self._reports(result['reports'])
        if result.get('calibration_id'):
            ident=result['calibration_id'];index=self.reports.findData(ident)
            if index<0:self.reports.addItem(result['status']+' · '+ident[:12],ident);index=self.reports.count()-1
            self.reports.setCurrentIndex(index)
        self.output.setPlainText(json.dumps(result,ensure_ascii=False,indent=2))
        self.status.setText('未完成：'+str(result['error']) if result.get('ok') is False else
            '等待批准；当前数据尚未修改。' if result.get('requires_approval') else '证据/计算结果已返回；工程确认仍需单独完成。')
        if result.get('svg_path'):self.svg.load(result['svg_path'])
        if result.get('object_id'):
            selected=self.objects.findData(result['object_id'])
            if selected<0:
                _,snapshot=self.bridge._current_evidence()
                obj=next((r for r in snapshot['objects'] if r['id']==result['object_id']),None)
                if obj:self.objects.addItem(obj['role']+' · '+obj['code'],obj['id']);selected=self.objects.count()-1
            if selected>=0:self.objects.setCurrentIndex(selected)
        self.pending=result.get('proposal_id') if result.get('requires_approval') else None
        self.approve.setEnabled(bool(self.pending))
        return result

    def run_tool(self,tool):
        return self.show_result(self.bridge.execute(tool,{'object_id':self.objects.currentData()}))

    def bind(self):
        path,_=QFileDialog.getOpenFileName(self,'绑定同一来源图纸','','CAD (*.dwg *.dxf)')
        if path:
            try:
                directory,index=self.bridge.bind_source(path);self.show_result(dict(status='BOUND',source_sha256=index['source_sha256'],directory=str(directory)))
            except Exception as e:self.show_result(dict(ok=False,error=str(e)))

    def boundary(self):
        result=self.bridge.execute('explain_review_issue',{'object_id':self.objects.currentData()})
        if not result.get('ok'):self.show_result(result);return
        self.show_result(self.bridge.execute('prepare_boundary_revision',dict(object_id=self.objects.currentData(),input_fingerprint=result['input_fingerprint'])))

    def template(self):
        from pathlib import Path
        path,_=QFileDialog.getSaveFileName(self,'保存空白控制点表','control_points.csv','CSV (*.csv)')
        if path:
            Path(path).write_text('id,source_x,source_y,target_x,target_y,role,evidence\n',encoding='utf-8-sig')
            self.status.setText('已保存空表。role 填 control 或 check；evidence 填测量来源；独立检查点不参与拟合。')

    def fit(self):
        from cad2gis.control_points import read_points
        path,_=QFileDialog.getOpenFileName(self,'导入控制点与独立检查点','','Control points (*.csv *.json)')
        if path:
            try:
                report=self.bridge.register_control_points(read_points(path),source_crs=self.source.text().strip(),target_crs=self.target.text().strip(),tolerance_m=float(self.tolerance.text()),method=self.method.currentText())
                self.calibration_id=report['calibration_id'];self.show_result(report)
            except Exception as e:self.show_result(dict(ok=False,error=str(e)))

    def calibrate(self):
        self.show_result(self.bridge.execute('prepare_calibration',{'calibration_id':self.reports.currentData() or ''}))

    def apply(self):
        if self.pending:
            proposal=self.pending;self.pending=None;self.approve.setEnabled(False)
            self.show_result(self.bridge.approve(proposal));self.refresh()
