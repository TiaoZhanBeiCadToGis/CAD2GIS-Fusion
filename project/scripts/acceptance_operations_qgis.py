"""Exercise only the installed plugin in a real QGIS Desktop, using a data copy."""
import csv
import json
import os
from pathlib import Path
import shutil
import time
import traceback

from qgis.PyQt.QtCore import QTimer,Qt
from qgis.PyQt.QtTest import QTest
from qgis.core import QgsProject,QgsVectorLayer
from qgis.utils import iface,plugins,loadPlugin,startPlugin

output=Path(os.environ['FIBERWEAVE_OPERATIONS_OUTPUT']); output.mkdir(parents=True,exist_ok=True)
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
        if 'tracenet_cad2gis' not in plugins: assert loadPlugin('tracenet_cad2gis') and startPlugin('tracenet_cad2gis')
        plugin=plugins['tracenet_cad2gis']; project=QgsProject.instance()
        assert project.read(os.environ['FIBERWEAVE_OPERATIONS_SOURCE'])
        plugin.show_workbench(); QTest.qWait(350); wb=plugin.workbench
        assert wb.ready,wb.status.text()
        from qgis_plugin.cad2gis_design.workbench.network import capture
        from qgis_plugin.cad2gis_design.workbench.editing import working_layers,normalize_work_tree,ORDER
        from cad2gis.design.live_network import fingerprint
        from cad2gis.design.live_operations import plan_reliability,simulate_reliability_candidate
        roles=working_layers(project); source=Path(next(iter(roles.values())).source().split('|')[0])
        shutil.copy2(source,output/'engineering.gpkg'); shutil.copy2(source.parent/'workspace.json',output/'workspace.json')
        for role,layer in roles.items():
            layer.setDataSource(str(output/'engineering.gpkg')+'|layername='+role,role,'ogr')
            layer.setCustomProperty('fiberweave/workspace',str(output))
        normalize_work_tree(project); assert project.write(str(output/'Engineering.qgz'))
        wb.refresh(); p=wb.operations; iface.mainWindow().showMaximized()
        for key in ('trace','quantities','reliability'):
            assert not wb.actions[key].icon().isNull() and wb.actions[key].isEnabled()
        assert wb.toolbar.toolButtonStyle()==Qt.ToolButtonIconOnly
        original=capture(project); source_geometries={o['id']:o['source_wkb'] for o in original['objects']}
        assert len(original['objects'])==125
        assert [n.name() for n in project.layerTreeRoot().findGroup('Working').children()]==list(ORDER)
        report['checks'].append('installed icon actions, canonical English eight-layer tree, real 125-object data copy'); save()

        def analyze(kind):
            p.show_mode(kind); QTest.qWait(100); QTest.mouseClick(p.run,Qt.LeftButton)
            until=time.monotonic()+120
            while p.task is not None and time.monotonic()<until: QTest.qWait(50)
            QTest.qWait(350)
            assert p.task is None,'task timeout'
            assert p.result is not None,p.last_error or p.summary.text()
            assert not p.last_error,p.last_error
            return p.result

        imb=next(o for o in original['objects'] if o['role']=='IMB')
        wb._select([imb['id']]); QTest.mouseClick(p.use_selection,Qt.LeftButton)
        p.direction.setCurrentIndex(p.direction.findData('UPSTREAM'))
        trace=analyze('TRACE'); assert trace['summary']['premises']==1
        assert any(x['kind']=='SITE' for x in trace['rows'])
        p.highlight_result(); QTest.qWait(200)
        assert imb['id'] in wb.selected
        p.export_csv(output/'trace.csv'); assert (output/'trace.csv').exists()
        iface.mainWindow().grab().save(str(output/'trace.png'))
        report['trace']=trace['summary']; report['checks'].append('map-selected IMB upstream trace to SITE, highlight and CSV'); save()

        p.show_mode('QUANTITIES'); p.selected.setChecked(False)
        quantities=analyze('QUANTITIES'); report['inventory']=quantities['summary']
        assert quantities['summary']['cable_installation_length_m']>700
        assert quantities['summary']['households_unknown_premises']==17
        assert not quantities['summary']['total_complete']
        p.view.setCurrentIndex(p.view.findData('CABLE_LOAD'))
        assert p.table.rowCount()==25
        p.export_csv(output/'cable-loading.csv'); assert (output/'cable-loading.csv').exists()
        p.view.setCurrentIndex(p.view.findData('CARRIER_USE')); assert p.table.rowCount()>0
        p.view.setCurrentIndex(p.view.findData('GROUPS')); assert p.table.rowCount()>0
        p.view.setCurrentIndex(0)
        directory=p.last_directory
        standalone=QgsVectorLayer(str(directory/'analysis.gpkg')+'|layername=QUANTITIES_LINES','standalone','ogr')
        assert standalone.isValid() and standalone.fields().indexFromName('INPUT_FP')>=0
        assert next(standalone.getFeatures())['INPUT_FP']==quantities['fingerprint']; del standalone
        p.export_rates_template(output/'rates-template.csv'); assert (output/'rates-template.csv').exists(),p.last_error
        # Test values are explicitly not a market estimate; never modify original rates/data.
        with (output/'rates-template.csv').open(encoding='utf-8-sig',newline='') as f: rates=list(csv.DictReader(f))
        for row in rates:
            if row['specification']: row.update(unit_price='1',currency='XTS')
        with (output/'test-rates.csv').open('w',encoding='utf-8-sig',newline='') as f:
            writer=csv.DictWriter(f,fieldnames=['item_code','specification','unit','unit_price','currency']); writer.writeheader(); writer.writerows(rates)
        p.load_rates(output/'test-rates.csv'); assert not p.export.isEnabled()
        priced=analyze('QUANTITIES'); assert priced['summary']['priced_subtotals'].get('XTS',0)>0
        p.clear_rates()
        cable=next(o for o in original['objects'] if o['role']=='CABLE')
        wb._select([cable['id']]); p.selected.setChecked(True)
        selected=analyze('QUANTITIES'); QTest.qWait(500)
        assert p.export.isEnabled(),p.summary.text()
        assert all(row['object_id']==cable['id'] for row in selected['rows'])
        p.export_csv(output/'selected-cable.csv'); assert not p.last_error,p.last_error
        p.selected.setChecked(False)
        report['checks'].append('physical quantities, unknown households/prices, persisted GPKG fingerprint, rate template/import, selected scope survives layer refresh'); save()

        p.object.setCurrentIndex(0); p.propose.setChecked(True)
        risk=analyze('RELIABILITY'); report['failure']=risk['summary']
        assert risk['summary']['lost_premises']>0 and risk['candidates']
        chosen=min(risk['candidates'],key=lambda c:(-c['restored_premises'],c['length_m']))
        verified=simulate_reliability_candidate(p.snapshot,risk,chosen['id'])
        assert verified['restored_premises']==chosen['restored_premises']>0
        report['protection']={k:chosen[k] for k in ('id','target_code','code','route_ids','length_m','restored_premises','remaining_lost_premises','simulation')}
        failure=risk['summary']['failure_id']; old_snapshot=capture(project)
        iface.mainWindow().grab().save(str(output/'protection-preview.png'))
        for row in range(p.table.rowCount()):
            item=p.table.item(row,0)
            if item.data(Qt.UserRole).get('id')==chosen['id']: item.setCheckState(Qt.Checked); break
        QTest.mouseClick(p.apply,Qt.LeftButton); QTest.qWait(500)
        assert not p.last_error,p.last_error
        scenario_path=project.fileName(); assert scenario_path!=str(output/'Engineering.qgz')
        after=capture(project); assert len(after['objects'])==126
        assert all(o['source_wkb']==source_geometries[o['id']] for o in after['objects'] if o['id'] in source_geometries)
        p.object.setCurrentIndex(p.object.findData(failure)); p.propose.setChecked(False)
        retest=analyze('RELIABILITY'); report['after_protection']=retest['summary']
        assert retest['summary']['lost_premises']==chosen['remaining_lost_premises']
        p.show_mode('QUANTITIES'); p.scope.setCurrentIndex(p.scope.findData('DELTA')); p.slack.setValue(5); p.end_reserve.setValue(2)
        delta=analyze('QUANTITIES'); report['delta']=delta['summary']
        assert (p.last_directory/'baseline.json').exists()
        assert delta['summary']['cable_installation_length_m']>0
        assert abs(delta['summary']['cable_procurement_length_m']-(chosen['length_m']*1.05+4))<.01
        p.export_csv(output/'incremental-quantities.csv'); assert not p.last_error,p.last_error
        iface.mainWindow().grab().save(str(output/'incremental-quantities.png'))
        project.write(); expected=fingerprint(capture(project))
        assert project.read(scenario_path); QTest.qWait(400); wb.refresh()
        assert fingerprint(capture(project))==expected
        report['scenario_project']=scenario_path
        report['checks'].append('actual carrier bypass accepted as version, same cable fault retested, original geometries preserved, incremental procurement and baseline persisted, QGZ reopened'); save()

        p.show_mode('QUANTITIES'); p.scope.setCurrentIndex(0); p.slack.setValue(0); p.end_reserve.setValue(0)
        analyze('QUANTITIES')
        layer=working_layers(project)['IMB']; layer.startEditing(); f=next(layer.getFeatures())
        layer.changeAttributeValue(f.id(),layer.fields().indexFromName('NB_LOC_TOT'),99)
        p.export_csv(output/'stale-must-not-exist.csv'); assert not (output/'stale-must-not-exist.csv').exists()
        assert p.last_error; layer.rollBack(); QTest.qWait(250)
        report['checks'].append('live edits reject stale export')
        ready=os.environ.get('FIBERWEAVE_OPERATIONS_READY')
        if ready:
            assert project.read(ready); QTest.qWait(350); wb.refresh()
            p.selected.setChecked(False); p.scope.setCurrentIndex(0); p.clear_rates()
            final=analyze('QUANTITIES'); assert len(capture(project)['objects'])==125
            wb.layers.zoom(wb.records); wb.actions['street'].trigger(); QTest.qWait(1000)
            project.write(); iface.mainWindow().grab().save(str(output/'ready-operations.png'))
            report['ready_project']=project.fileName(); report['ready_summary']=final['summary']
        report['errors']=errors; assert not errors,errors
        report['status']='PASS'
    except Exception:
        report['status']='FAIL'; report['error']=traceback.format_exc()
    save()


QTimer.singleShot(1800,run)
