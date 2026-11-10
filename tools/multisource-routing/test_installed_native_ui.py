"""Real offscreen QGIS UI: menu, preview loading, project isolation and cancel."""
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
fixture=ROOT/'.codex-build/plan-group-portals/render_updated_ui.py'
prefix=fixture.read_text('utf8').split('window.resize(1600,1100)')[0].replace("PACKAGE=BUILD/'package'","PACKAGE=Path('C:/Users/ssss/AppData/Roaming/QGIS/QGIS3/profiles/default/python/plugins')");exec(compile(prefix,str(fixture),'exec'))
REPORT=ROOT/'outputs/multisource-routing-20261106/ui-native';REPORT.mkdir(exist_ok=True)
plugin.show_multisource_design();panel=wb.multisource
assert any('多源通行网络' in action.text() for action in iface.menus)
assert wb.tabs.currentWidget() is panel
assert panel.manifest.text().endswith('project.json')
assert Path(panel.building_model.text()).is_file() and Path(panel.road_model.text()).is_file()
panel.reference.click();assert panel.metrics.rowCount()==6;assert panel.result['project_id']=='Plan'
panel.load_result.click();app.processEvents();assert not errors,errors
window.resize(1650,1150);window.show();wb.setFloating(True);wb.resize(1080,1050);wb.show();app.processEvents()
wb.grab().save(str(REPORT/'多源通行设计界面.png'))
sentinel=QgsVectorLayer('Point?crs=EPSG:32629','原工程保留测试','memory');project.addMapLayer(sentinel);sentinel_id=sentinel.id()
panel.project_choice.setCurrentIndex(1);assert panel.output is None
panel.reference.click();assert panel.result['project_id']=='EJA02'
panel.load_project('surfaces');app.processEvents()
assert project.mapLayer(sentinel_id) is not None
assert any('尚未解决的地面' in l.name() for l in project.mapLayers().values())
assert any('本轮分析输入' in l.name() for l in project.mapLayers().values())
assert not errors,errors
# Editing an asset invalidates the native load receipt, including DBF/geometry.
import json,hashlib,tempfile,shutil,time
from cad2gis.design.multisource_routing_job import verify_native_export
receipt=verify_native_export(panel.output)
candidate=next(k for k in receipt['assets_sha256'] if k.endswith('.geojson'))
asset=panel.output/candidate;before=asset.read_bytes()
try:
    asset.write_bytes(before+b' ')
    try:verify_native_export(panel.output)
    except ValueError:pass
    else:raise AssertionError('Changed layer asset accepted')
finally:asset.write_bytes(before)
panel.project_choice.setCurrentIndex(0);assert panel.output is None and not panel.result
# Invoke a real worker and cancel only this task; the user's QGIS processes are untouched.
panel.outdir.setText(str(REPORT/'cancelled-jobs'));panel.run('PREPARE')
assert panel.process and panel.process.state()!=0
panel.cancel_job();deadline=time.monotonic()+20
while panel.process.state()!=0 and time.monotonic()<deadline:
    app.processEvents();time.sleep(.03)
assert panel.process.state()==0,'Owned worker did not stop after cancel'
assert json.loads((panel.output/'run-status.json').read_text('utf8'))['status']=='CANCELLED'
assert project.mapLayer(sentinel_id) is not None
assert not errors,errors
wb.grab().save(str(REPORT/'多源任务取消状态.png'))
print('REAL_QGIS_MULTISOURCE_MENU_PREVIEW_ASSET_GUARD_PROJECT_ISOLATION_CANCEL_PASS',flush=True)
plugin.unload();project.clear();window.close();gc.collect();app.exitQgis()
