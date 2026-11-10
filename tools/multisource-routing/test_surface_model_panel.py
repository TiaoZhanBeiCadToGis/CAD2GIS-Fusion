"""Native surface-model selection and request protocol without inference/solve."""
from pathlib import Path
import argparse,importlib,importlib.util,json,os,sys,time,gc,traceback

ROOT=Path(__file__).resolve().parents[2]


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--package',type=Path,required=True);parser.add_argument('--output',type=Path,required=True);parser.add_argument('--source-ui',action='store_true');args=parser.parse_args()
    package=args.package.resolve();out=args.output.resolve();out.mkdir(parents=True,exist_ok=True)
    os.environ['QT_QPA_PLATFORM']='offscreen';os.environ['QGIS_CUSTOM_CONFIG_PATH']=str(out/'isolated-profile');sys.stdout.reconfigure(encoding='utf8');sys.path.insert(0,str(package.parent))
    importlib.import_module(package.name+'.bootstrap').prepare_engine_imports(str(package/'engine'));importlib.import_module('scripts.build_qgis_project')
    prefix='qgis_plugin.cad2gis_design.workbench';importlib.import_module(prefix)
    if args.source_ui:
        spec=importlib.util.spec_from_file_location(prefix+'.multisource',package/'engine/qgis_plugin/cad2gis_design/workbench/multisource.py');module=importlib.util.module_from_spec(spec);sys.modules[spec.name]=module;exec(compile((ROOT/'tools/multisource-routing/multisource_panel.py').read_text('utf8'),str(spec.origin),'exec'),module.__dict__)
    from qgis.core import QgsApplication,QgsProject
    from qgis.gui import QgsMapCanvas,QgsMessageBar
    from qgis.PyQt.QtCore import QProcess
    from qgis.PyQt.QtGui import QFont,QFontDatabase
    from qgis.PyQt.QtWidgets import QMainWindow,QAction,QMessageBox,QLabel
    app=QgsApplication([],False);app.initQgis();window=QMainWindow();canvas=QgsMapCanvas();window.setCentralWidget(canvas)
    for font in ['C:/Windows/Fonts/msyh.ttc','C:/Windows/Fonts/segoeui.ttf']:QFontDatabase.addApplicationFont(font)
    app.setFont(QFont('Microsoft YaHei',10));warnings=[];QMessageBox.warning=lambda parent,title,text,*a:warnings.append(str(text));QMessageBox.information=lambda *a:None
    class Iface:
        def __init__(self):self.menus=[];self.actions={};self.bar=QgsMessageBar()
        def mainWindow(self):return window
        def mapCanvas(self):return canvas
        def addPluginToMenu(self,name,action):self.menus.append(action)
        def removePluginMenu(self,name,action):self.menus.remove(action)
        def addToolBarIcon(self,action):pass
        def removeToolBarIcon(self,action):pass
        def addToolBar(self,toolbar):return window.addToolBar(toolbar)
        def addDockWidget(self,area,dock):window.addDockWidget(area,dock)
        def removeDockWidget(self,dock):window.removeDockWidget(dock)
        def messageBar(self):return self.bar
        def __getattr__(self,name):
            if name.startswith('action'):
                def action():
                    if name not in self.actions:self.actions[name]=QAction(name,window)
                    return self.actions[name]
                return action
            raise AttributeError(name)
    plugin=importlib.import_module(package.name+'.plugin').FiberWeavePlugin(Iface());plugin.initGui();plugin.show_multisource_design();panel=plugin.workbench.multisource
    report={'package':str(package),'source_ui_overlay':args.source_ui,'checks':[],'solver_or_inference_started':False,'user_qgis_changed':False};errors=[]
    def record_error(kind,error,trace):errors.append(str(error));traceback.print_exception(kind,error,trace,file=sys.stdout)
    sys.excepthook=record_error
    def events():
        app.processEvents();time.sleep(.01)
        if errors:raise RuntimeError(errors[0])
    def until(predicate,seconds=8):
        end=time.monotonic()+seconds
        while not predicate() and time.monotonic()<end:events()
        assert predicate(),'Timed out waiting for UI/request process'
    def launch(mode):
        panel.run(mode);until(lambda:panel.output is not None and (panel.output/'observed-request.json').is_file())
        assert not panel.surface_model.isEnabled() and not panel.primary_source.isEnabled() and not panel.allow_shared_boundary_entry.isEnabled() and panel.cancel.isEnabled()
        request=json.loads((panel.output/'observed-request.json').read_text('utf8'));panel.cancel_job();until(lambda:panel.process.state()==QProcess.NotRunning and panel.surface_model.isEnabled())
        assert (panel.output/'cancel.request').is_file() and panel.primary_source.isEnabled() and panel.allow_shared_boundary_entry.isEnabled()
        return request
    def reject_changed_policy():
        previous_output=panel.output;previous_result=dict(panel.result);previous_manual=panel._manual_revision_directory;previous_process=panel.process;count=len(warnings)
        panel.run('SOLVE');events()
        assert len(warnings)==count+1 and '共边规则已更改，请先重新生成参考面' in warnings[-1],'Changed shared-entry policy did not explicitly refuse frozen SOLVE'
        assert panel.output==previous_output and panel.result==previous_result and panel._manual_revision_directory==previous_manual and panel.process is previous_process
        del warnings[count:]
    try:
        window.show();plugin.workbench.setFloating(True);plugin.workbench.resize(900,760);events()
        assert hasattr(panel,'surface_model'),'No surface-model selection control'
        assert hasattr(panel,'allow_shared_boundary_entry'),'No main shared-boundary entry policy control'
        assert panel.allow_shared_boundary_entry.isChecked()
        panel.allow_shared_boundary_entry.setChecked(False);panel.project_choice.setCurrentIndex(panel.project_choice.findData('EJA02'));assert not panel.allow_shared_boundary_entry.isChecked()
        panel.allow_shared_boundary_entry.setChecked(True);panel.project_choice.setCurrentIndex(panel.project_choice.findData('Plan'));assert not panel.allow_shared_boundary_entry.isChecked()
        panel.project_choice.setCurrentIndex(panel.project_choice.findData('EJA02'));assert panel.allow_shared_boundary_entry.isChecked()
        panel.allow_shared_boundary_entry.setChecked(False);panel.project_choice.setCurrentIndex(panel.project_choice.findData('Plan'));panel.allow_shared_boundary_entry.setChecked(True)
        panel.set_manual_active(True);assert not panel.allow_shared_boundary_entry.isEnabled();panel.set_manual_active(False);assert panel.allow_shared_boundary_entry.isEnabled()
        report['checks'].append('main_shared_entry_defaults_plan_on_eja_off_and_remembers_explicit_per_project_choice')
        assert panel.surface_model.currentData()=='PRIMITIVES','Simplified geometry is not the default'
        assert all(not field.isVisible() for field in [panel.model_python,panel.building_model,panel.road_model])
        assert not any(label.isVisible() for label in panel.findChildren(QLabel) if label.text() in {'本地模型Python','建筑模型','道路模型'})
        assert panel.prepare.text()=='生成简化参考面' and '非实时' in panel.source_note.text()
        plugin.workbench.grab().save(str(out/'primitives-default.png'));report['checks'].append('primitives_default_hides_model_fields_and_labels_with_honest_reference_text')
        runtime=out/'request-runtime';(runtime/'multisource_runtime').mkdir(parents=True)
        (runtime/'multisource_runtime/multisource_worker.py').write_text("from pathlib import Path\nimport json,sys,time\nr=json.loads(Path(sys.argv[1]).read_text('utf8'));o=Path(r['output_directory']);(o/'observed-request.json').write_text(json.dumps(r),'utf8')\nwhile not (o/'cancel.request').exists():time.sleep(.02)\n(o/'run-status.json').write_text(json.dumps({'status':'CANCELLED'}),'utf8')\n",'utf8')
        bundle=out/'tiny-bundle';(bundle/'data').mkdir(parents=True);manifest=bundle/'project.json';manifest.write_text(json.dumps({'format':'fiberweave.multisource-survey.v1','project_id':'Plan','data_directory':'data'}),'utf8')
        panel.runtime=runtime;panel.manifest.setText(str(manifest));panel.outdir.setText(str(out/'jobs'));panel.model_python.clear();panel.building_model.clear();panel.road_model.clear()
        provider=panel.primary_source.currentData();request=launch('PREPARE');assert request['surface_model']=='PRIMITIVES' and request['primary_provider']==provider and request['allow_shared_boundary_entry'] is True and 'dependency_config' not in request
        old_output=panel.output;old_result=dict(panel.result);panel.allow_shared_boundary_entry.setChecked(False);assert panel.output==old_output and panel.result==old_result and '重新生成' in panel.status.text()
        request=launch('ALL');assert request['surface_model']=='PRIMITIVES' and request['allow_shared_boundary_entry'] is False and 'dependency_config' not in request
        report['checks'].append('primitive_prepare_sends_typed_model_without_model_dependencies_and_cancel_restores_state')
        saved_output=panel.output;saved_result=dict(panel.result);panel.surface_model.setCurrentIndex(panel.surface_model.findData('VISION'));events()
        assert panel.output==saved_output and panel.result==saved_result and panel.primary_source.currentData()==provider
        assert all(field.isVisible() for field in [panel.model_python,panel.building_model,panel.road_model])
        assert all(any(label.isVisible() for label in panel.findChildren(QLabel) if label.text()==text) for text in ['本地模型Python','建筑模型','道路模型'])
        panel.model_python.setText('user-python.exe');panel.building_model.setText('building.onnx');panel.road_model.setText('road.onnx');request=launch('PREPARE')
        assert request['surface_model']=='VISION' and request['dependency_config']=={'model_python':'user-python.exe','models':{'BUILDING':{'path':'building.onnx'},'ROAD':{'path':'road.onnx'}}}
        plugin.workbench.grab().save(str(out/'vision-model-fields.png'));report['checks'].append('vision_restores_model_rows_and_existing_dependency_request_without_losing_output_or_provider')
        legacy=out/'legacy-job';(legacy/'prepared').mkdir(parents=True);(legacy/'resolved-survey.json').write_text(json.dumps({'config':{'primary_provider':'Google'}}),'utf8');(legacy/'prepared/prepared-proof.json').write_text(json.dumps({'primary_provider':'Google'}),'utf8')
        panel.restore_source(legacy);assert panel.surface_model.currentData()=='VISION' and panel.primary_source.currentData()=='Google'
        panel.output=legacy;panel.result={'prepared_directory':str(legacy/'prepared')};panel.surface_model.setCurrentIndex(panel.surface_model.findData('PRIMITIVES'));request=launch('SOLVE')
        assert request['prepared_directory']==str(legacy/'prepared') and request['surface_model']=='VISION' and request['allow_shared_boundary_entry'] is True and 'dependency_config' not in request
        report['checks'].append('old_prepared_proof_keeps_legacy_vision_origin_for_solve_after_new_generation_mode_changes')
        current=out/'primitive-job';(current/'prepared').mkdir(parents=True);(current/'resolved-survey.json').write_text(json.dumps({'config':{'primary_provider':'Esri','surface_model':'PRIMITIVES'}}),'utf8');(current/'prepared/prepared-proof.json').write_text(json.dumps({'primary_provider':'Esri','surface_model':'PRIMITIVES','allow_shared_boundary_entry':False}),'utf8')
        panel.restore_source(current);assert panel.surface_model.currentData()=='PRIMITIVES' and panel.primary_source.currentData()=='Esri' and not panel.allow_shared_boundary_entry.isChecked()
        panel.allow_shared_boundary_entry.setChecked(True)
        panel.output=current;panel.result={'prepared_directory':str(current/'prepared')};manual_guard=out/'retained-manual-on-policy-reject';manual_guard.mkdir();panel._manual_revision_directory=manual_guard;reject_changed_policy()
        panel.restore_source(current);panel.output=current;panel.result={'prepared_directory':str(current/'prepared')};panel.surface_model.setCurrentIndex(panel.surface_model.findData('VISION'));request=launch('SOLVE');assert request['surface_model']=='PRIMITIVES' and request['prepared_directory']==str(current/'prepared') and 'dependency_config' not in request
        assert request['allow_shared_boundary_entry'] is False,'Next-generation checkbox silently reinterpreted the frozen entry policy'
        report['checks'].append('primitive_prepared_proof_keeps_its_origin_even_when_next_generation_vision_is_selected')
        panel.surface_model.setCurrentIndex(panel.surface_model.findData('PRIMITIVES'))
        manual=out/'manual-revision';manual.mkdir();panel._manual_revision_directory=manual;old_output=panel.output;panel.surface_model.setCurrentIndex(panel.surface_model.findData('VISION'));assert panel._manual_revision_directory==manual and panel.output==old_output
        request=launch('PREPARE');assert request['manual_revision_directory']==str(manual) and 'dependency_config' not in request
        report['checks'].append('saved_primitive_origin_restores_and_manual_revision_remains_priority_when_surface_model_changes')
        panel._manual_revision_directory=None;panel.project_choice.setCurrentIndex(panel.project_choice.findData('EJA02'));eja=out/'legacy-eja';(eja/'prepared').mkdir(parents=True);(eja/'prepared/prepared-proof.json').write_text(json.dumps({'primary_provider':'Google'}),'utf8');panel.restore_source(eja);assert not panel.allow_shared_boundary_entry.isChecked()
        eja_manifest=bundle/'eja.json';eja_manifest.write_text(json.dumps({'format':'fiberweave.multisource-survey.v1','project_id':'EJA02','data_directory':'data'}),'utf8');panel.manifest.setText(str(eja_manifest));panel.output=eja;panel.result={'prepared_directory':str(eja/'prepared')};panel.allow_shared_boundary_entry.setChecked(True);reject_changed_policy()
        panel.restore_source(eja);panel.output=eja;panel.result={'prepared_directory':str(eja/'prepared')};request=launch('SOLVE');assert request['allow_shared_boundary_entry'] is False
        report['checks'].append('frozen_shared_entry_policy_restores_and_solve_uses_project_legacy_fallback_without_reinterpretation')
        report['status']='PASS';report['warnings']=warnings;assert not warnings,warnings
    except Exception as error:report.update(status='FAIL',error=str(error));raise
    finally:
        (out/'surface-model-ui-check.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),'utf8');print(json.dumps(report,ensure_ascii=False),flush=True)
        plugin.unload();QgsProject.instance().clear();window.close();app.processEvents();gc.collect();app.exitQgis()
    return 0


if __name__=='__main__':raise SystemExit(main())
