"""Launch the actual packaged workbench without adding repository code paths."""
from pathlib import Path
import argparse
import gc
import importlib
import json
import os
import sys
import time
from urllib.parse import parse_qs,urlencode


def main():
    parser = argparse.ArgumentParser(); parser.add_argument('--package', type=Path, required=True); parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(); package = args.package.resolve(); out = args.output.resolve(); out.mkdir(parents=True, exist_ok=True)
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'; os.environ['QGIS_CUSTOM_CONFIG_PATH'] = str(out/'test-profile')
    sys.stdout.reconfigure(encoding='utf8'); sys.path.insert(0, str(package.parent))
    bootstrap = importlib.import_module(package.name+'.bootstrap'); bootstrap.prepare_engine_imports(str(package/'engine'))
    builder = importlib.import_module('scripts.build_qgis_project')
    assert Path(builder.__file__).resolve().is_relative_to(package)
    from qgis.core import QgsApplication, QgsProject, QgsCoordinateReferenceSystem
    from qgis.gui import QgsMapCanvas, QgsMessageBar
    from qgis.PyQt.QtWidgets import QMainWindow, QAction, QMessageBox
    from qgis.PyQt.QtGui import QFontDatabase,QFont
    app = QgsApplication([], False); app.initQgis(); project = QgsProject.instance(); project.setCrs(QgsCoordinateReferenceSystem('EPSG:3857'))
    for path in ['C:/Windows/Fonts/msyh.ttc','C:/Windows/Fonts/segoeui.ttf']: QFontDatabase.addApplicationFont(path)
    app.setFont(QFont('Microsoft YaHei',10))
    window = QMainWindow(); canvas = QgsMapCanvas(); window.setCentralWidget(canvas); canvas.setDestinationCrs(project.crs())
    warnings = []; QMessageBox.warning = lambda parent, title, text, *a: warnings.append(str(text)); QMessageBox.information = lambda *a: None
    class Iface:
        def __init__(self): self.menus = []; self.docks = []; self.bar = QgsMessageBar()
        def mainWindow(self): return window
        def mapCanvas(self): return canvas
        def addPluginToMenu(self, name, action): self.menus.append(action)
        def removePluginMenu(self, name, action): self.menus.remove(action)
        def addToolBarIcon(self, action): return None
        def removeToolBarIcon(self, action): return None
        def addToolBar(self, toolbar): return window.addToolBar(toolbar)
        def addDockWidget(self, area, dock): self.docks.append(dock); window.addDockWidget(area, dock)
        def removeDockWidget(self, dock): window.removeDockWidget(dock)
        def actionOpenProject(self, *a): return QAction('Open project', window)
        def actionAddWmsLayer(self): return QAction('WMS', window)
        def actionMoveFeature(self): return QAction('Move', window)
        def actionVertexTool(self): return QAction('Vertex', window)
        def messageBar(self): return self.bar
        def setActiveLayer(self, layer): return None
        def addProject(self, path): return project.read(path)
    plugin = None
    try:
        module = importlib.import_module(package.name+'.plugin'); plugin = module.FiberWeavePlugin(Iface()); plugin.initGui(); plugin.show_workbench()
        wb = plugin.workbench; imagery = wb.imagery
        actual_module = sys.modules[type(imagery).__module__]
        assert Path(actual_module.__file__).resolve().is_relative_to(package), actual_module.__file__
        assert 'qgis_plugin.tracenet_cad2gis.presenter' not in sys.modules
        imagery.add_esri(); layer = imagery.current(); identity = layer.id(); imagery.add_esri()
        assert len(project.mapLayers()) == 1 and imagery.current().id() == identity
        assert int(parse_qs(layer.source())['zmax'][0]) == 18 and 'url=https://' in layer.source()
        layer.setDataSource(urlencode({'type':'xyz','url':actual_module.ESRI_XYZ_URL,'zmin':0,'zmax':23}),layer.name(),'wms');layer.setOpacity(.42);layer.setCustomProperty('keep/user','retained')
        imagery.add_esri()
        assert layer.id()==identity and int(parse_qs(layer.source())['zmax'][0])==18 and 'url=https://' in layer.source()
        assert abs(layer.opacity()-.42)<1e-9 and layer.customProperty('keep/user')=='retained'
        assert '18级' in imagery.info.text() and not warnings, warnings
        presenter = importlib.import_module(package.name+'.presenter'); presenter.restore_basemaps(project)
        layers = [l for l in project.mapLayers().values() if parse_qs(l.source()).get('url') == [actual_module.ESRI_XYZ_URL]]
        assert len(layers) == 1 and layers[0].id() == identity
        presenter.set_basemap(wb.iface, 'esri')
        assert project.layerTreeRoot().findLayer(identity).itemVisibilityChecked()
        plugin.show_multisource_design(); assert wb.tabs.currentWidget() is wb.multisource
        panel=wb.multisource
        assert panel.primary_source.currentData()=='Esri'
        panel.output=out/'previous-prepared';panel.result={'status':'PREPARED'}
        panel.primary_source.setCurrentIndex(panel.primary_source.findData('Google'))
        assert panel.output is None and panel.result=={}
        panel.outdir.setText(str(out/'owned-cancelled-job'));panel.run('PREPARE')
        assert panel.process is not None and panel.process.state()!=0
        assert not panel.primary_source.isEnabled()
        request=json.loads((panel.output/'request.json').read_text('utf8'))
        assert request['primary_provider']=='Google'
        panel.cancel_job();deadline=time.monotonic()+25
        while panel.process.state()!=0 and time.monotonic()<deadline:
            app.processEvents();time.sleep(.03)
        assert panel.process.state()==0,'Only this test job must cancel'
        app.processEvents();assert panel.primary_source.isEnabled()
        panel.project_choice.setCurrentIndex(1);assert panel.primary_source.currentData()=='Google'
        panel.project_choice.setCurrentIndex(0);assert panel.primary_source.currentData()=='Google'
        panel.primary_source.setCurrentIndex(panel.primary_source.findData('Esri'))
        existing_ids=set(project.mapLayers())
        panel.reference.click()
        assert panel.result['status']=='BLOCKED_GEOMETRY'
        assert not (panel.output/'prepared/prepared-proof.json').exists()
        panel.load_surface.click();app.processEvents()
        assert existing_ids<=set(project.mapLayers())
        assert any('公共共边入口' in layer.name() for layer in project.mapLayers().values())
        assert not warnings,warnings
        window.resize(1450,1000); window.show(); wb.setFloating(True); wb.resize(1050,940); wb.show(); app.processEvents()
        png = out/'packaged-workbench.png'; assert wb.grab().save(str(png))
        report = {'status':'PASS','package':str(package),'imagery_module':actual_module.__file__,'show_workbench':True,'esri_max_zoom':18,'duplicate_esri_layers':False,'source_dropdown':panel.primary_source.currentData(),'selected_provider_written_to_real_job_request':request['primary_provider'],'source_change_cleared_previous_preparation':True,'owned_job_cancelled':True,'blocked_plan_native_preview_loaded':True,'existing_layers_retained':True,'warnings':warnings,'png':str(png),'user_project_opened_or_saved':False,'installed_plugin_changed':False}
    except Exception as exc:
        report = {'status':'FAIL','package':str(package),'reason':type(exc).__name__+':'+str(exc),'warnings':warnings}
    finally:
        if plugin is not None:
            try: plugin.unload()
            except Exception: pass
        project.clear(); window.close(); app.processEvents(); gc.collect(); app.exitQgis()
    (out/'packaged-workbench-check.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), 'utf8')
    print(json.dumps(report, ensure_ascii=False), flush=True)
    return 0 if report['status']=='PASS' else 1


if __name__ == '__main__':
    raise SystemExit(main())
