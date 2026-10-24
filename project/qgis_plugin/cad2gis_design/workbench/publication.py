"""Current-state assurance and reproducible, portable QGIS review packages."""
from datetime import datetime, timezone
import csv
import hashlib
import json
from pathlib import Path
from uuid import uuid4

from qgis.PyQt import sip
from qgis.PyQt.QtCore import Qt, QUrl
from qgis.PyQt.QtGui import QDesktopServices
from qgis.PyQt.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QFormLayout,
    QLabel, QLineEdit, QPushButton, QTableWidget, QTableWidgetItem,
    QAbstractItemView, QPlainTextEdit, QProgressBar)
from qgis.core import (QgsApplication, QgsCoordinateReferenceSystem, QgsProject,
                       QgsReferencedRectangle, QgsTask, QgsVectorLayer)

from cad2gis.design.live_assurance import assess_design
from cad2gis.design.live_network import fingerprint
from .editing import ORDER, ROLE_KEY, working_layers
from .network import capture, publish, _write_layer, _json
from .operations import _csv_cell, write_result_csv
from .drawing import create_review_layout


def _csv(path, rows, columns, input_fp):
    with path.open('w', encoding='utf-8-sig', newline='') as stream:
        writer=csv.DictWriter(stream, fieldnames=columns+['input_fingerprint'], extrasaction='ignore')
        writer.writeheader()
        for row in rows:
            writer.writerow({k:_csv_cell(v) for k,v in dict(row,input_fingerprint=input_fp).items()
                             if k in writer.fieldnames})


def create_review_package(project, snapshot, assurance, metadata):
    """Freeze saved data only. Never save, switch or alter the user's project."""
    current=capture(project)
    expected=fingerprint(snapshot)
    if current['fingerprint']!=expected or assurance.get('fingerprint')!=expected:
        raise ValueError('STALE · 工作层已变化，请重新执行交付校核。')
    if current['unsaved']:
        raise ValueError('请先保存工作层编辑，再编制审阅包。未保存数据仍可预览校核。')
    # Re-evaluate at the release boundary rather than trusting a mutable UI flag.
    checked=assess_design(current, assurance.get('options'))
    if not checked['release_allowed']:
        raise ValueError('BLOCKED · 存在阻断项，请修复后重新校核。')
    if not metadata.get('title','').strip() or not metadata.get('revision','').strip():
        raise ValueError('请填写图纸名称和版本。')
    metadata={k:str(metadata.get(k,'')).strip()[:120] for k in ('title','revision','author')}
    directory=Path(current['workspace'])/'releases'/('review-'+datetime.now().strftime('%Y%m%d-%H%M%S')+'-'+uuid4().hex[:6])
    directory.mkdir(parents=True,exist_ok=False)
    portable=QgsProject()
    try:
        _json(directory/'input.json',current)
        _json(directory/'assurance.json',checked)
        _json(directory/'quantities.json',checked['quantities'])
        _csv(directory/'findings.csv',checked['findings'],
             ['id','rule_id','severity','object_id','code','detail','recommendation'],expected)
        _csv(directory/'rules.csv',checked['checks'],['id','title','status','severity','scope','basis'],expected)
        write_result_csv(directory/'inventory.csv',checked['quantities'])
        _csv(directory/'schedule.csv',checked['quantities']['summary'].get('item_groups',[]),
             ['item_code','specification','unit','category','status','quantity','known_quantity_subtotal','unknown_quantity_objects','object_ids'],expected)
        source_metadata=json.loads((Path(current['workspace'])/'workspace.json').read_text(encoding='utf-8'))
        source_metadata.update(workspace_id=str(uuid4()),release_class='DRAFT_REVIEW_ONLY',
                               parent_project=current['project'],parent_fingerprint=expected)
        source_metadata.pop('scenario_root',None)
        # Preserve provenance as evidence, without making it a runtime dependency.
        source_report=Path(source_metadata.get('source_report',''))
        if not source_report.is_absolute(): source_report=Path(current['workspace'])/source_report
        if source_report.is_file():
            (directory/'source-review.json').write_bytes(source_report.read_bytes())
            source_metadata['source_report']='source-review.json'
        _json(directory/'workspace.json',source_metadata)
        portable.setCrs(QgsCoordinateReferenceSystem(current['crs'])); portable.setTitle(metadata['title'])
        group=portable.layerTreeRoot().addGroup('Working')
        group.setCustomProperty('fiberweave/group','working')
        clones={}; gpkg=directory/'engineering.gpkg'
        for role, original in ((r,working_layers(project)[r]) for r in ORDER):
            source=original.clone(); source.setName(role)
            _write_layer(source,gpkg,project); del source
            layer=QgsVectorLayer(str(gpkg)+'|layername='+role,role,'ogr')
            if not layer.isValid() or layer.featureCount()!=original.featureCount():
                raise RuntimeError(role+' 审阅数据回读失败')
            layer.setRenderer(original.renderer().clone())
            if original.labeling(): layer.setLabeling(original.labeling().clone())
            layer.setLabelsEnabled(original.labelsEnabled())
            layer.setCustomProperty(ROLE_KEY,role)
            layer.setCustomProperty('fiberweave/workspace',str(directory))
            layer.setCustomProperty('fiberweave/input_fingerprint',expected)
            layer.setReadOnly(True)
            portable.addMapLayer(layer,False); group.addLayer(layer).setExpanded(False)
            clones[role]=layer
        copied=capture(portable)
        if copied['fingerprint']!=expected:
            raise RuntimeError('审阅数据与工作快照不一致，拒绝完成交付。')
        project_path=directory/'Review.qgz'
        portable.setFileName(str(project_path))
        drawing=create_review_layout(portable,clones,current,checked,metadata,directory)
        map_item=portable.layoutManager().layoutByName(drawing['layout_name']).referenceMap()
        portable.viewSettings().setDefaultViewExtent(QgsReferencedRectangle(map_item.extent(),map_item.crs()))
        portable.writeEntry('FiberWeave','release_class','DRAFT_REVIEW_ONLY')
        portable.writeEntry('FiberWeave','input_fingerprint',expected)
        if not portable.write(str(project_path)): raise RuntimeError('审阅工程保存失败')
        portable.clear()
        # No event processing between the capture and this boundary; also
        # detect external provider changes before declaring the package ready.
        end=capture(project)
        if end['unsaved'] or end['fingerprint']!=expected:
            raise ValueError('编制期间工作层变化，未完成审阅包。')
        files={p.name:hashlib.sha256(p.read_bytes()).hexdigest()
               for p in sorted(directory.iterdir()) if p.is_file()}
        manifest=dict(schema='FW-REVIEW-PACKAGE-1',created_utc=datetime.now(timezone.utc).isoformat(),
            deliverable_class='DRAFT_REVIEW_ONLY',approval='NOT_ASSESSED',input_fingerprint=expected,
            rule_version=checked['rule_version'],metadata=metadata,status=checked['status'],
            files_sha256=files,layout=drawing,source_project=current['project'],
            quantity_basis='ALL inventory; full geometry; no unapproved procurement allowances or rates',
            limitations=checked['unassessed'])
        _json(directory/'manifest.json',manifest)
        return directory
    except Exception as error:
        _json(directory/'INCOMPLETE.json',{'error':str(error),'input_fingerprint':expected})
        raise
    finally:
        portable.clear()


class DesignPublication(QWidget):
    def __init__(self,workbench):
        super().__init__(); self.wb=workbench; self.project=workbench.project
        self.task=None; self.closed=False; self.result=None; self.snapshot=None
        self.last_error=''; self.last_directory=None; self.package_directory=None
        layout=QVBoxLayout(self)
        hint=QLabel('当前工作层 → 交付校核 → 审阅图幅与数据包\n规则结果、工程清单与图纸绑定同一输入版本；行业规范未验证项单独列示。')
        hint.setWordWrap(True); layout.addWidget(hint)
        form=QFormLayout(); self.title=QLineEdit('Telecom Network Design Review'); self.title.setMaxLength(120)
        self.revision=QLineEdit('R01'); self.revision.setMaxLength(32)
        self.author=QLineEdit(); self.author.setPlaceholderText('Prepared by (optional)'); self.author.setMaxLength(80)
        form.addRow('Drawing title',self.title); form.addRow('Revision',self.revision); form.addRow('Prepared by',self.author)
        layout.addLayout(form)
        row=QHBoxLayout(); self.run=QPushButton('执行交付校核'); self.cancel=QPushButton('取消'); self.cancel.setEnabled(False)
        self.run.setProperty('role', 'primary')
        row.addWidget(self.run); row.addWidget(self.cancel); layout.addLayout(row)
        self.progress=QProgressBar(); self.progress.hide(); layout.addWidget(self.progress)
        self.summary=QLabel('尚未校核。审阅包不能替代签审后的施工图。'); self.summary.setWordWrap(True); layout.addWidget(self.summary)
        self.table=QTableWidget(0,4); self.table.setHorizontalHeaderLabels(['Severity','Rule','Object','Finding'])
        self.table.verticalHeader().hide(); self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers); self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(0,75); self.table.setColumnWidth(1,95); self.table.setColumnWidth(2,140)
        layout.addWidget(self.table,1)
        row=QHBoxLayout(); self.locate=QPushButton('定位问题'); self.export=QPushButton('编制审阅包'); self.export.setEnabled(False)
        row.addWidget(self.locate); row.addWidget(self.export); layout.addLayout(row)
        self.open=QPushButton('打开最新成果目录'); self.open.setEnabled(False); layout.addWidget(self.open)
        self.details=QPlainTextEdit(); self.details.setReadOnly(True); self.details.setMaximumHeight(155); layout.addWidget(self.details)
        self.run.clicked.connect(self.analyze); self.cancel.clicked.connect(lambda:self.task.cancel() if self.task else None)
        self.export.clicked.connect(self.export_package); self.locate.clicked.connect(self.locate_selected)
        self.table.itemSelectionChanged.connect(self.describe)
        self.open.clicked.connect(lambda:QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.package_directory))) if self.package_directory else None)

    def ensure_current(self):
        if not self.result or capture(self.project)['fingerprint']!=self.result['fingerprint']:
            raise ValueError('STALE · 工作层已变化，请重新校核。')

    def refresh(self):
        self.run.setEnabled(bool(working_layers(self.project)) and self.task is None)
        if self.result:
            try: self.ensure_current()
            except Exception:
                self.export.setEnabled(False); self.summary.setText('STALE · 工作层已变化，先前校核不适用于当前版本。')

    def analyze(self):
        if self.task or self.wb.planner.task or self.wb.operations.task:
            self.fail(ValueError('已有工程计算运行中，请完成或取消后继续。')); return
        try:
            self.wb.editor.stop_tools(); snapshot=capture(self.project)
        except Exception as error: self.fail(error); return
        self.result=None; self.last_error=''; self.export.setEnabled(False); self.table.setRowCount(0)
        self.run.setEnabled(False); self.cancel.setEnabled(True); self.progress.setRange(0,0); self.progress.show()
        self.summary.setText('正在校核当前工作层…')
        def work(task):
            if task.isCanceled(): return None
            result=assess_design(snapshot)
            return None if task.isCanceled() else result
        def done(error,result=None):
            if self.closed or sip.isdeleted(self): return
            self.task=None; self.run.setEnabled(True); self.cancel.setEnabled(False); self.progress.hide()
            if error: self.fail(error); return
            if result is None: self.summary.setText('已取消。'); return
            try:
                if capture(self.project)['fingerprint']!=snapshot['fingerprint']: raise ValueError('校核期间工作层变化，请重新执行。')
                self.last_directory=publish(self.project,snapshot,result,'ASSURANCE')
                self.snapshot=snapshot; self.result=result
                self.table.setRowCount(len(result['findings']))
                for index,row in enumerate(result['findings']):
                    for col,value in enumerate((row['severity'],row['rule_id'],row['code'],row['detail'])):
                        item=QTableWidgetItem(str(value)); item.setData(Qt.UserRole,row); self.table.setItem(index,col,item)
                blockers=sum(f['severity']=='BLOCKER' for f in result['findings'])
                self.summary.setText(f"{result['status']} · {blockers} 阻断项 · {len(result['findings'])-blockers} 待复核项\n{len(result['checks'])} 条规则记录（不等同于行业规范覆盖率）")
                self.details.setPlainText(json.dumps({'checks':result['checks'],'unassessed':result['unassessed']},ensure_ascii=False,indent=2))
                self.export.setEnabled(result['release_allowed'])
            except Exception as exc: self.fail(exc)
        self.task=QgsTask.fromFunction('FiberWeave · Design assurance',work,on_finished=done)
        QgsApplication.taskManager().addTask(self.task)

    def describe(self):
        items=self.table.selectedItems()
        if items: self.details.setPlainText(json.dumps({k:v for k,v in items[0].data(Qt.UserRole).items() if k!='geometry'},ensure_ascii=False,indent=2))

    def locate_selected(self):
        try:
            self.ensure_current(); refs=list(dict.fromkeys(i.data(Qt.UserRole)['object_id'] for i in self.table.selectedItems()
                                                          if i.data(Qt.UserRole)['object_id'] in self.wb.records))
            if refs: self.wb._select(refs); self.wb.layers.zoom(refs)
        except Exception as error: self.fail(error)

    def export_package(self):
        try:
            self.ensure_current(); self.export.setEnabled(False); self.last_error=''
            directory=create_review_package(self.project,self.snapshot,self.result,
                dict(title=self.title.text(),revision=self.revision.text(),author=self.author.text()))
            self.package_directory=directory; self.open.setEnabled(True)
            self.summary.setText('审阅包已生成 · DRAFT REVIEW ONLY\n'+str(directory))
            self.export.setEnabled(True)
        except Exception as error: self.fail(error)

    def fail(self,error):
        self.last_error=str(error); self.summary.setText(self.last_error)
        self.wb.iface.messageBar().pushWarning('FiberWeave',self.last_error)

    def dispose(self):
        self.closed=True
        if self.task: self.task.cancel()
