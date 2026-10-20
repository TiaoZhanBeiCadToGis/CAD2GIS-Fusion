"""Installed-plugin desktop acceptance; only a detached copy is modified."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import time
import traceback
import faulthandler
from qgis.PyQt.QtCore import QTimer, Qt
from qgis.PyQt.QtTest import QTest
from qgis.core import QgsProject
from qgis.utils import iface, plugins, loadPlugin, startPlugin

output=Path(os.environ['FIBERWEAVE_PUBLICATION_OUTPUT']); output.mkdir(parents=True,exist_ok=True)
report={'status':'RUNNING','checks':[]}; errors=[]
_trace=(output/'native-stacks.log').open('w')
faulthandler.enable(_trace)
faulthandler.dump_traceback_later(90,file=_trace,repeat=True)


def save():
    (output/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')


def run():
    import sys
    def hook(kind,error,tb):
        errors.append(''.join(traceback.format_exception(kind,error,tb)))
        (output/'qgis-errors.log').write_text('\n'.join(errors),encoding='utf-8')
    sys.excepthook=hook
    try:
        if 'tracenet_cad2gis' not in plugins: assert loadPlugin('tracenet_cad2gis') and startPlugin('tracenet_cad2gis')
        plugin=plugins['tracenet_cad2gis']; project=QgsProject.instance()
        assert project.read(os.environ['FIBERWEAVE_PUBLICATION_SOURCE'])
        plugin.show_workbench(); QTest.qWait(350); wb=plugin.workbench
        assert wb.ready, wb.status.text()
        from qgis_plugin.cad2gis_design.workbench.network import capture
        from qgis_plugin.cad2gis_design.workbench.editing import working_layers,normalize_work_tree,ORDER
        from qgis_plugin.cad2gis_design.workbench.publication import create_review_package
        roles=working_layers(project); source=Path(next(iter(roles.values())).source().split('|')[0])
        shutil.copy2(source,output/'engineering.gpkg'); shutil.copy2(source.parent/'workspace.json',output/'workspace.json')
        for role,layer in roles.items():
            layer.setDataSource(str(output/'engineering.gpkg')+'|layername='+role,role,'ogr')
            layer.setCustomProperty('fiberweave/workspace',str(output))
        normalize_work_tree(project); assert project.write(str(output/'Engineering.qgz'))
        wb.refresh(); p=wb.publication; iface.mainWindow().showMaximized()
        assert wb.toolbar.toolButtonStyle()==Qt.ToolButtonIconOnly
        assert not wb.actions['publication'].icon().isNull()
        wb.actions['publication'].trigger(); QTest.qWait(200)
        assert wb.tabs.currentWidget() is p
        assert [n.name() for n in project.layerTreeRoot().findGroup('Working').children()]==list(ORDER)
        original=capture(project); geometry={o['id']:o['source_wkb'] for o in original['objects']}
        report['checks'].append('installed toolbar entry, engineering navigation, canonical eight-layer tree'); save()

        def analyze():
            QTest.mouseClick(p.run,Qt.LeftButton)
            deadline=time.monotonic()+120
            while p.task is not None and time.monotonic()<deadline: QTest.qWait(50)
            QTest.qWait(300)
            assert p.task is None,'task timeout'
            assert p.result is not None,p.last_error or p.summary.text()
            assert not p.last_error,p.last_error
            return p.result

        result=analyze(); report['assurance']=result['summary']; report['network']=result['network_summary']
        assert result['status']=='REVIEW_REQUIRED' and result['release_allowed']
        assert result['summary']['rules_unassessed']>=4
        assert result['quantities']['summary']['households_unknown_premises']==17
        p.table.selectRow(0); QTest.mouseClick(p.locate,Qt.LeftButton); QTest.qWait(100)
        assert wb.selected
        iface.mainWindow().grab().save(str(output/'assurance.png'))

        # Input edit invalidates old review. A freshly checked edit buffer may
        # be inspected, but cannot be frozen before it is saved.
        imb=working_layers(project)['IMB']; f=next(imb.getFeatures())
        assert imb.startEditing(); imb.changeAttributeValue(f.id(),imb.fields().indexFromName('NB_LOC_TOT'),12)
        p.export_package(); assert 'STALE' in p.last_error and p.package_directory is None
        QTest.qWait(300); changed=analyze()
        assert changed['fingerprint']!=result['fingerprint']
        p.export_package(); assert '保存' in p.last_error and p.package_directory is None
        imb.rollBack(); QTest.qWait(300)
        report['checks'].append('stale export rejected; current edit buffer inspected; unsaved freeze rejected')

        cable=working_layers(project)['CABLE']; cf=next(cable.getFeatures())
        assert cable.startEditing(); cable.changeAttributeValue(cf.id(),cable.fields().indexFromName('NB_FIBRE_UTIL'),999999)
        QTest.qWait(300); blocked=analyze()
        assert blocked['status']=='BLOCKED' and not blocked['release_allowed'] and not p.export.isEnabled()
        report['blocking_findings']=[{k:v for k,v in f.items() if k!='geometry'} for f in blocked['findings'] if f['severity']=='BLOCKER']
        cable.rollBack(); QTest.qWait(300)
        result=analyze(); p.title.setText('AGA · Telecom Network Design Review'); p.revision.setText('R01')
        QTest.mouseClick(p.export,Qt.LeftButton); QTest.qWait(350)
        assert not p.last_error,p.last_error
        directory=p.package_directory; assert directory and (directory/'manifest.json').is_file()
        manifest=json.loads((directory/'manifest.json').read_text(encoding='utf-8'))
        assert manifest['input_fingerprint']==original['fingerprint']
        for name,sha in manifest['files_sha256'].items(): assert hashlib.sha256((directory/name).read_bytes()).hexdigest()==sha,name
        assert not (directory/'INCOMPLETE.json').exists()
        assert Path(project.fileName()).resolve()==(output/'Engineering.qgz').resolve(),project.fileName()
        assert capture(project)['fingerprint']==original['fingerprint']
        assert all(o['source_wkb']==geometry[o['id']] for o in capture(project)['objects'])
        report['package']=str(directory); report['manifest']=manifest
        report['checks'].append('capacity contradiction blocks release; drawing/inventory/QA share input; every payload hash verified; original geometry and active project preserved'); save()

        moved=output/'relocated-review'; shutil.copytree(directory,moved)
        detached=QgsProject(); assert detached.read(str(moved/'Review.qgz'))
        assert len(detached.layoutManager().layouts())==1
        assert capture(detached)['fingerprint']==original['fingerprint']
        assert Path(capture(detached)['workspace']).resolve()==moved.resolve()
        for layer in working_layers(detached).values():
            assert Path(layer.source().split('|')[0]).resolve()==(moved/'engineering.gpkg').resolve()
        detached.clear()
        report['checks'].append('portable review project relocated and reopened; editable two-page QGIS layout and identical data')
        report['phase']='OPEN_REVIEW'; save()
        # Leave a native editable layout visible in its own review project.
        assert project.read(str(directory/'Review.qgz')); QTest.qWait(350); wb.refresh()
        wb.actions['publication'].trigger(); QTest.qWait(100)
        iface.mapCanvas().setDestinationCrs(project.layoutManager().layouts()[0].referenceMap().crs())
        iface.mapCanvas().setExtent(project.layoutManager().layouts()[0].referenceMap().extent())
        iface.mapCanvas().refresh(); QTest.qWait(250)
        iface.openLayoutDesigner(project.layoutManager().layouts()[0]); QTest.qWait(500)
        iface.mainWindow().grab().save(str(output/'ready-project.png'))
        assert not errors,'QGIS callback exceptions'
        report['status']='PASS'; save(); faulthandler.cancel_dump_traceback_later()
    except Exception:
        report['status']='FAIL'; report['error']=traceback.format_exc(); save(); faulthandler.cancel_dump_traceback_later()
        iface.messageBar().pushCritical('FiberWeave acceptance',report['error'][-400:])


save(); QTimer.singleShot(1600,run)
