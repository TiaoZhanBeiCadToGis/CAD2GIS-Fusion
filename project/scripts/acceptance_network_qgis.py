"""Installed QGIS Desktop acceptance: live edit -> graph -> two completions -> growth."""
import json
import os
from pathlib import Path
import shutil
import traceback
import time

from qgis.PyQt.QtCore import Qt,QTimer
from qgis.PyQt.QtTest import QTest
from qgis.core import QgsProject,QgsGeometry,QgsCoordinateTransform,QgsCoordinateReferenceSystem
from qgis.utils import iface,plugins,loadPlugin,startPlugin

output=Path(os.environ['FIBERWEAVE_NETWORK_OUTPUT']); output.mkdir(parents=True,exist_ok=True)
report={'status':'RUNNING','checks':[]}; errors=[]


def save():
    (output/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')


def run():
    import sys
    def hook(kind,error,tb):
        errors.append(''.join(traceback.format_exception(kind,error,tb)))
        (output/'qgis-errors.log').write_text('\n'.join(errors),encoding='utf-8')
    sys.excepthook=hook
    try:
        if 'tracenet_cad2gis' not in plugins:
            assert loadPlugin('tracenet_cad2gis') and startPlugin('tracenet_cad2gis')
        plugin=plugins['tracenet_cad2gis']
        project=QgsProject.instance(); assert project.read(os.environ['FIBERWEAVE_NETWORK_SOURCE'])
        plugin.show_workbench(); QTest.qWait(400)
        wb=plugin.workbench; assert wb.ready,wb.status.text()
        from qgis_plugin.cad2gis_design.workbench.editing import working_layers,normalize_work_tree,ORDER
        from qgis_plugin.cad2gis_design.workbench.network import capture
        from cad2gis.design.live_network import build_network
        # Work on a real copy; original user data and files remain unchanged.
        roles=working_layers(project); source=Path(next(iter(roles.values())).source().split('|')[0])
        shutil.copy2(source,output/'engineering.gpkg'); shutil.copy2(source.parent/'workspace.json',output/'workspace.json')
        for role,layer in roles.items():
            layer.setDataSource(str(output/'engineering.gpkg')+'|layername='+role,role,'ogr')
            layer.setCustomProperty('fiberweave/workspace',str(output))
        normalize_work_tree(project); assert project.write(str(output/'Engineering.qgz'))
        wb.refresh(); p=wb.planner; iface.mainWindow().showMaximized()
        for action in wb.actions.values(): assert not action.icon().isNull(),action.objectName()
        assert wb.toolbar.toolButtonStyle()==Qt.ToolButtonIconOnly
        assert [n.name() for n in project.layerTreeRoot().findGroup('Working').children()]==list(ORDER)
        report['checks'].append('installed UI; English canonical tree; icon-only actions'); save()

        def analyze(kind):
            p.show_mode(kind); QTest.qWait(100); QTest.mouseClick(p.run,Qt.LeftButton)
            deadline=time.monotonic()+90
            while p.task is not None and time.monotonic()<deadline: QTest.qWait(50)
            QTest.qWait(180)
            assert p.task is None,'task timeout'
            assert p.result is not None,p.last_error or p.summary.text()
            return p.result

        baseline=analyze('TOPOLOGY'); report['baseline']=baseline['summary']; save()
        assert baseline['summary']['connected_premises']==17
        # Add two actual manual IMB features to the working edit buffer, using
        # locations on a real carrier. They are explicitly acceptance additions.
        wb.actions['edit'].trigger(); editor=wb.editor
        editor.role.setCurrentIndex(editor.role.findData('IMB')); editor.begin()
        carriers=list(roles['INFRASTRUCTURE'].getFeatures())
        carrier=max(carriers,key=lambda f:f.geometry().length()).geometry()
        additions=[]
        for fraction in (.35,.65):
            point=carrier.interpolate(carrier.length()*fraction)
            to_imb=QgsCoordinateTransform(roles['INFRASTRUCTURE'].crs(),roles['IMB'].crs(),project)
            point.transform(to_imb)
            editor.session.add_geometry(point,{'NB_LOC_TOT':4},prefix='QA')
        live=capture(project); assert live['unsaved']
        additions=[o['id'] for o in live['objects'] if o['role']=='IMB' and o['code'].startswith('QA-')]
        assert len(additions)==2
        edited=analyze('TOPOLOGY'); report['after_edit']=edited['summary']; save()
        assert edited['summary']['premises']==19 and edited['summary']['unconnected_premises']==2
        editor.session.save(); wb.refresh()
        report['checks'].append('topology reads two new IMB directly from unsaved edit buffer'); save()
        p.access.setValue(25); p.maximum.setValue(1500)
        first=analyze('COMPLETION'); assert len(first['candidates'])==2,len(first['candidates'])
        assert all(c['route_ids'] for c in first['candidates'])
        assert all(c['target_code'].startswith('PBO-') for c in first['candidates'])
        report['routes']=[{k:c[k] for k in ('code','target_code','length_m','route_ids','access_m')} for c in first['candidates']]
        iface.mapCanvas().refresh(); QTest.qWait(500); iface.mainWindow().grab().save(str(output/'completion-preview.png'))
        p.table.item(0,0).setCheckState(Qt.Checked); QTest.mouseClick(p.apply,Qt.LeftButton); QTest.qWait(350)
        assert not p.last_error,p.last_error
        first_path=project.fileName(); first_graph=build_network(capture(project),{})
        assert first_graph['summary']['connected_premises']==18,first_graph['summary']
        second=analyze('COMPLETION'); assert len(second['candidates'])==1
        p.table.item(0,0).setCheckState(Qt.Checked); QTest.mouseClick(p.apply,Qt.LeftButton); QTest.qWait(350)
        assert not p.last_error,p.last_error
        second_path=project.fileName(); completed=analyze('TOPOLOGY'); report['completed']=completed['summary']
        assert completed['summary']['connected_premises']==19
        empty=analyze('COMPLETION'); assert not empty['candidates']
        report['checks'].append('two partial completion iterations: 17 -> 18 -> 19, no duplicate proposals'); save()
        assert Path(first_path).exists() and Path(second_path).exists()
        # Selected growth plus explicit assumptions for missing source counts.
        layer=working_layers(project)['IMB']; f=next(f for f in layer.getFeatures() if str(f['fw_uuid'])==additions[0])
        layer.selectByIds([f.id()]); p.scope.setCurrentIndex(p.scope.findData('SELECTED')); p.fallback.setValue(8)
        growth=analyze('GROWTH'); selected=next(d for d in growth['demand'] if d['object_id']==additions[0])
        assert selected['before']==4 and selected['after']==8
        assert next(d for d in growth['demand'] if d['object_id']==additions[1])['after']==4
        report['growth']={'selected':selected,'candidates':len(growth['candidates']),'capacities':growth['capacities']}
        p.check_all(True); QTest.mouseClick(p.apply,Qt.LeftButton); QTest.qWait(350)
        assert not p.last_error,p.last_error
        final_path=project.fileName(); final_snapshot=capture(project)
        assert project.read(final_path); QTest.qWait(350); wb.refresh()
        reopened=capture(project)
        assert reopened['fingerprint']==final_snapshot['fingerprint']
        assert len([o for o in reopened['objects'] if o['role']=='CABLE'])==27
        report['checks'].append('selected growth scenario, persisted UUIDs/geometries, QGZ reopen'); save()
        # Freshness check: editing a feature must reject a previously made plan.
        p.scope.setCurrentIndex(0); check=analyze('GROWTH')
        from qgis_plugin.cad2gis_design.workbench.network import fork_scenario
        layer=working_layers(project)['IMB']; layer.startEditing(); feature=next(layer.getFeatures())
        layer.changeAttributeValue(feature.id(),layer.fields().indexFromName('NB_LOC_TOT'),37)
        try:
            fork_scenario(project,p.snapshot,check,[check['candidates'][0]['id']])
            raise AssertionError('stale plan accepted')
        except ValueError as e: assert '变化' in str(e)
        layer.rollBack(); QTest.qWait(200)
        report['checks'].append('changed live input rejects stale scenario application'); save()
        p.scope.setCurrentIndex(0); analyze('TOPOLOGY'); wb.layers.zoom(wb.records)
        plugin.workbench.actions['street'].trigger(); QTest.qWait(1200)
        project.setTitle('FiberWeave · Network acceptance'); project.write()
        iface.mainWindow().grab().save(str(output/'final-network.png'))
        report['final_project']=final_path; report['parent_projects']=[first_path,second_path]
        report['errors']=errors; assert not errors,errors
        ready=os.environ.get('FIBERWEAVE_NETWORK_READY')
        if ready:
            assert project.read(ready); QTest.qWait(350); wb.refresh()
            p.scope.setCurrentIndex(0)
            final=analyze('TOPOLOGY')
            assert final['summary']['objects']==125 and final['summary']['connected_premises']==17
            wb.layers.zoom(wb.records); wb.actions['street'].trigger(); QTest.qWait(1000)
            assert project.write()
            iface.mainWindow().grab().save(str(output/'ready-network.png'))
            report['ready_project']=project.fileName(); report['ready_summary']=final['summary']
            report['checks'].append('original working project restored with canonical tree and live topology')
        report['status']='PASS'
    except Exception:
        report['status']='FAIL'; report['error']=traceback.format_exc()
    save()


QTimer.singleShot(1800,run)
