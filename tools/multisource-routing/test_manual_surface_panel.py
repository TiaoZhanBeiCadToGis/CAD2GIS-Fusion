"""Native QGIS regression for the manual-edit controller and asynchronous protocol."""
from pathlib import Path
import argparse,importlib,importlib.util,json,os,sys,time,gc,traceback,hashlib

ROOT=Path(__file__).resolve().parents[2]


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--package',type=Path,required=True);parser.add_argument('--output',type=Path,required=True);parser.add_argument('--real-input',type=Path);parser.add_argument('--pending-input',type=Path);parser.add_argument('--preview-fixture',type=Path);parser.add_argument('--source-ui',action='store_true');parser.add_argument('--expected-pending-owners',type=int);parser.add_argument('--expected-pending-hard-issues',type=int);args=parser.parse_args()
    package=args.package.resolve();out=args.output.resolve();out.mkdir(parents=True,exist_ok=True)
    os.environ['QT_QPA_PLATFORM']='offscreen';os.environ['QGIS_CUSTOM_CONFIG_PATH']=str(out/'isolated-profile');sys.stdout.reconfigure(encoding='utf8');sys.path.insert(0,str(package.parent))
    importlib.import_module(package.name+'.bootstrap').prepare_engine_imports(str(package/'engine'));importlib.import_module('scripts.build_qgis_project')
    prefix='qgis_plugin.cad2gis_design.workbench';importlib.import_module(prefix)
    for filename,name in [('workbench_layout.py','adaptive_layout'),('workbench_topology.py','topology_panel'),('manual_surface_panel.py','manual_surface'),('multisource_panel.py','multisource'),('workbench_live.py','live')]:
        path=ROOT/'tools/multisource-routing'/filename
        if not args.source_ui or not path.exists():continue
        spec=importlib.util.spec_from_file_location(prefix+'.'+name,package/'engine/qgis_plugin/cad2gis_design/workbench'/(name+'.py'));module=importlib.util.module_from_spec(spec);sys.modules[spec.name]=module;exec(compile(path.read_text('utf8'),str(spec.origin),'exec'),module.__dict__)
    from qgis.core import QgsApplication,QgsProject,QgsVectorLayer,QgsRectangle,QgsGeometry,QgsFeature
    from qgis.gui import QgsMapCanvas,QgsMessageBar
    from qgis.PyQt.QtCore import QTimer,QProcess
    from qgis.PyQt.QtGui import QFontDatabase,QFont
    from qgis.PyQt.QtWidgets import QMainWindow,QAction,QMessageBox
    app=QgsApplication([],False);app.initQgis();project=QgsProject.instance();window=QMainWindow();canvas=QgsMapCanvas();window.setCentralWidget(canvas)
    for font in ['C:/Windows/Fonts/msyh.ttc','C:/Windows/Fonts/segoeui.ttf']:QFontDatabase.addApplicationFont(font)
    app.setFont(QFont('Microsoft YaHei',10))
    warnings=[];QMessageBox.warning=lambda parent,title,text,*a:warnings.append(str(text));QMessageBox.information=lambda *a:None
    class Iface:
        def __init__(self):self.active=None;self.actions={};self.menus=[];self.bar=QgsMessageBar()
        def mainWindow(self):return window
        def mapCanvas(self):return canvas
        def activeLayer(self):return self.active
        def setActiveLayer(self,layer):self.active=layer;return True
        def __getattr__(self,name):
            if name.startswith('action'):
                def action():
                    if name not in self.actions:self.actions[name]=QAction(name,window)
                    return self.actions[name]
                return action
            raise AttributeError(name)
        def addPluginToMenu(self,name,action):self.menus.append(action)
        def removePluginMenu(self,name,action):self.menus.remove(action)
        def addToolBarIcon(self,action):pass
        def removeToolBarIcon(self,action):pass
        def addToolBar(self,toolbar):return window.addToolBar(toolbar)
        def addDockWidget(self,area,dock):window.addDockWidget(area,dock)
        def removeDockWidget(self,dock):window.removeDockWidget(dock)
        def messageBar(self):return self.bar
    iface=Iface();plugin=importlib.import_module(package.name+'.plugin').FiberWeavePlugin(iface);plugin.initGui();plugin.show_workbench();owner=plugin.workbench.multisource
    report={'checks':[],'user_qgis_changed':False,'source_ui_overlay':args.source_ui};callback_errors=[]
    def record_error(kind,error,trace):
        callback_errors.append(str(error));traceback.print_exception(kind,error,trace,file=sys.stdout)
        (out/'callback-errors.txt').write_text(''.join(traceback.format_exception(kind,error,trace)),'utf8')
    sys.excepthook=record_error
    def events():
        app.processEvents();time.sleep(.01)
        if callback_errors:raise RuntimeError('Qt callback: '+callback_errors[0])
    def until(predicate,seconds=8):
        end=time.monotonic()+seconds
        while not predicate() and time.monotonic()<end:events()
        assert predicate(),'Timed out waiting for the asynchronous controller'
    controller=None
    try:
        assert hasattr(owner,'manual'),'No manual surface-edit entry in the multi-source panel'
        from qgis_plugin.cad2gis_design.workbench.manual_surface import ManualSurfacePanel
        def feature(code,kind,coords):return {'type':'Feature','properties':{'CODE':code,'owner_code':code if kind=='BUILDING' else '', 'review_class':kind,'action':'REPLACE'},'geometry':{'type':'Polygon','coordinates':[coords]}}
        def box(x,y,w,h):return [[x,y],[x+w,y],[x+w,y+h],[x,y+h],[x,y]]
        fc={'type':'FeatureCollection','crs':{'type':'name','properties':{'name':'EPSG:32629'}},'features':[feature('B1','BUILDING',box(500001,3600001,2,2)),feature('R1','ROAD',box(500000,3600000,10,1)),feature('O1','OPEN_GROUND',box(500003,3600001,7,9))]}
        passages={'type':'FeatureCollection','crs':fc['crs'],'features':[]}
        prepared=out/'source-prepared';prepared.mkdir(exist_ok=True);(prepared/'design-surfaces.json').write_text(json.dumps({'crs':'EPSG:32629','layers':{}}),'utf8');before=(prepared/'design-surfaces.json').read_bytes()
        preview=prepared/'design-surfaces-review-required.json';preview.write_bytes(before);preview_sha=hashlib.sha256(before).hexdigest()
        # Delayed fixture process isolates Qt responsiveness and the CLI contract;
        # geometric acceptance remains covered by the real backend suite.
        fixture=out/'protocol_fixture.py';fixture.write_text("import json,sys,time\nfrom pathlib import Path\nr=json.loads(Path(sys.argv[1]).read_text('utf8'));time.sleep(.2)\no=Path(r['output_directory']);o.mkdir(parents=True,exist_ok=True)\nif r['action']=='EXPORT':\n Path(r['surface_edits_file']).write_text("+repr(json.dumps(fc))+",'utf8');Path(r['passage_edits_file']).write_text("+repr(json.dumps(passages))+",'utf8');print(json.dumps({'status':'EXPORTED'}))\nelse:\n d=json.loads(Path(r['surface_edits_file']).read_text('utf8'));bad=any(f['properties'].get('CODE')=='BAD' for f in d['features']);p={'status':'REJECTED_REVISION' if bad else 'VALIDATED_REVISION_AWAITING_PREPARE','solve_ready':False,'issues':[{'CODE':'BAD','review_class':'ROAD','message':'Test geometry needs correction'}] if bad else []};(o/'revision-proof.json').write_text(json.dumps(p),'utf8');print(json.dumps(dict(p,proof_file=str(o/'revision-proof.json'))));sys.exit(2 if bad else 0)\n",'utf8')
        existing=QgsVectorLayer('Point?crs=EPSG:32629','USER_LAYER','memory');project.addMapLayer(existing);iface.setActiveLayer(existing);canvas.setExtent(QgsRectangle(499900,3599900,500100,3600100));original_extent=QgsRectangle(canvas.extent())
        controller=ManualSurfacePanel(owner,prepared,out/'revision',backend_script=fixture);owner.manual_editor=controller;owner.set_manual_active(True)
        assert not owner.primary_source.isEnabled() and not owner.solve.isEnabled()
        controller.show();pulses=[];timer=QTimer();timer.timeout.connect(lambda:pulses.append(1));timer.start(15);controller.start();until(lambda:controller.state=='EDITING');timer.stop()
        assert hasattr(controller,'accept_research'),'No explicit manual research-draft acceptance control'
        assert hasattr(controller,'auto_open') and controller.auto_open.isChecked(),'No default automatic open-ground update control'
        assert not controller.accept_research.isChecked() and controller.review_note.isEnabled() and controller.review_note.text().strip()
        assert len(pulses)>3,'EXPORT blocked the Qt event loop';assert len(controller.layers)==5 and project.mapLayer(existing.id()) is existing and canvas.extent()==original_extent
        assert all(layer.isEditable() for layer in controller.layers.values());assert (prepared/'design-surfaces.json').read_bytes()==before
        report['checks'].append('dedicated_edit_layers_preserve_project_and_readonly_source')
        from qgis.core import Qgis
        for key in ('BUILDING','ROAD','OPEN_GROUND'):
            layer=controller.layers[key];selection=layer.selectionProperties()
            assert selection.selectionRenderingMode()==Qgis.SelectionRenderingMode.CustomSymbol,'Selected polygon still uses opaque default highlight'
            assert selection.selectionSymbol() is not None
            assert selection.selectionSymbol().symbolLayer(0).brushStyle()==__import__('qgis.PyQt.QtCore',fromlist=['Qt']).Qt.NoBrush
        report['checks'].append('selected_surfaces_use_outline_only_custom_selection')
        road=controller.layers['ROAD'];controller.kind.setCurrentIndex(controller.kind.findData('ROAD'));assert iface.activeLayer() is road
        calls=[];iface.actionVertexToolActiveLayer().triggered.connect(lambda:calls.append('vertex'));iface.actionAddFeature().triggered.connect(lambda:calls.append('add'));controller.nodes.click();controller.draw.click();assert calls==['vertex','add']
        first=next(road.getFeatures());road.selectByIds([first.id()]);controller.delete.click();assert road.featureCount()==0;controller.undo.click();assert road.featureCount()==1
        report['checks'].append('native_actions_delete_and_real_undo')
        add=controller.layers['ADD'];f=QgsFeature(add.fields());f.setGeometry(QgsGeometry.fromWkt('LINESTRING (500003 3600002,500008 3600002)'));assert add.addFeature(f)
        surface_file,passage_file=controller.write_snapshot(out/'roundtrip');saved=json.loads(surface_file.read_text('utf8'));lines=json.loads(passage_file.read_text('utf8'));assert len(saved['features'])==3 and len(lines['features'])==1 and lines['features'][0]['properties']['action']=='ADD' and lines['features'][0]['properties']['CODE']
        report['checks'].append('complete_snapshot_preserves_untouched_surfaces_and_added_lines')
        preview.write_bytes(before+b' ')
        road.changeAttributeValue(first.id(),road.fields().indexFromName('CODE'),'BAD');controller.review.click();until(lambda:controller.state=='EDITING');assert controller.issues.count()==1 and not controller.apply.isEnabled();controller.issues.setCurrentRow(0);controller.locate_issue(controller.issues.item(0));assert road.selectedFeatureCount()==1
        sent=json.loads((controller._attempt/'request.json').read_text('utf8'));assert sent['pending_preview_file']==str(preview) and sent['pending_preview_sha256']==preview_sha and sent['pending_preview_sha256']!=hashlib.sha256(preview.read_bytes()).hexdigest()
        assert 'accepted_manual_research_geometry' not in sent and 'review_note' not in sent,'Draft boundaries were accepted without the explicit checkbox'
        report['checks'].append('pending_preview_is_explicitly_pinned_at_session_start_instead_of_silently_rebased')
        report['checks'].append('rejected_review_retains_geometry_and_locates_code')
        controller.accept_research.setChecked(True);controller.review_note.clear();attempt=controller._attempt;controller.review.click();assert controller.state=='EDITING' and controller._attempt==attempt and not controller.apply.isEnabled(),'Empty manual review note launched validation'
        controller.review_note.setText('已按影像核对，接受本次边界作为非实测研究草案。');road.changeAttributeValue(first.id(),road.fields().indexFromName('CODE'),'R1');controller.review.click();until(lambda:controller.state=='VALIDATED');assert controller.apply.isEnabled() and not controller.solve_ready
        sent=json.loads((controller._attempt/'request.json').read_text('utf8'));assert sent['accepted_manual_research_geometry'] is True and sent['review_note']==controller.review_note.text()
        controller.review_note.setText('补充说明：后续仍需现场核查。');assert controller.state=='EDITING' and not controller.apply.isEnabled();controller.review.click();until(lambda:controller.state=='VALIDATED')
        report['checks'].append('research_draft_requires_explicit_unchecked_consent_and_note_and_changed_note_invalidates_validation')
        road.changeGeometry(first.id(),QgsGeometry.fromWkt('POLYGON ((500000 3600000,500009 3600000,500009 3600001,500000 3600001,500000 3600000))'));assert controller.state=='EDITING' and not controller.apply.isEnabled()
        controller.review.click();until(lambda:controller.state=='VALIDATING');road.changeAttributeValue(first.id(),road.fields().indexFromName('note'),'late edit');until(lambda:controller.state=='EDITING');assert not controller.apply.isEnabled()
        report['checks'].append('validation_never_claims_solve_ready_and_late_edits_invalidate_it')
        controller.review.click();until(lambda:controller.state=='VALIDATED');validated=controller.revision_directory
        runtime=out/'request-protocol-runtime';(runtime/'multisource_runtime').mkdir(parents=True,exist_ok=True)
        (runtime/'multisource_runtime/multisource_worker.py').write_text("import json,sys\nfrom pathlib import Path\nr=json.loads(Path(sys.argv[1]).read_text('utf8'));Path(r['output_directory'],'observed-request.json').write_text(json.dumps(r),'utf8')\n",'utf8')
        manifest=out/'tiny-bundle/project.json';manifest.parent.mkdir(exist_ok=True);(manifest.parent/'data').mkdir(exist_ok=True);manifest.write_text(json.dumps({'format':'fiberweave.multisource-survey.v1','project_id':'Plan','data_directory':'data'}),'utf8')
        owner.runtime=runtime;owner.manifest.setText(str(manifest));owner.outdir.setText(str(out/'production-requests'))
        owned=[layer.id() for layer in controller.layers.values()];print('Checking validated revision PREPARE request',flush=True);controller.apply.click();until(lambda:owner.process is not None and owner.process.state()==owner.process.NotRunning)
        request=json.loads((owner.output/'request.json').read_text('utf8'));assert request['mode']=='PREPARE' and request['manual_revision_directory']==str(validated) and 'prepared_directory' not in request
        assert owner.primary_source.isEnabled() and owner.solve.isEnabled() and not owner.all.isEnabled()
        assert all(project.mapLayer(key) is None for key in owned) and project.mapLayer(existing.id()) is existing and iface.activeLayer() is existing;assert (prepared/'design-surfaces.json').read_bytes()==before
        report['checks'].append('validated_revision_enters_new_prepare_request_without_inference_or_fake_solve')
        report['checks'].append('close_removes_only_owned_layers_and_preserves_source')
        print('Checking external layer removal',flush=True);replacement=ManualSurfacePanel(owner,prepared,out/'removed-layer-case',backend_script=fixture);replacement.load_snapshot(fc,passages)
        project.removeMapLayer(replacement.layers['ROAD'].id());assert replacement.state=='ERROR' and not replacement.apply.isEnabled(),'Removed editable layer left the revision usable'
        root=project.layerTreeRoot();node=root.findLayer(existing.id());replacement.group.addChildNode(node.clone());node.parent().removeChildNode(node)
        replacement.discard();assert replacement.state=='CLOSED' and project.mapLayer(existing.id()) is existing
        assert root.findLayer(existing.id()) is not None,'Cleanup removed a user layer moved inside the manual group from the visible tree'
        report['checks'].append('external_edit_layer_removal_invalidates_revision_and_moved_user_layers_survive_cleanup')
        legacy_input=out/'legacy-active-unknown';legacy_input.mkdir();unknown=feature('UNKNOWN','UNKNOWN',box(500001,3600001,1,2));legacy_source={'crs':'EPSG:32629','layers':{'design_scope':[feature('SCOPE','SCOPE',box(500000,3600000,10,10))],'unknown_ground':[unknown]}}
        (legacy_input/'design-surfaces.json').write_text(json.dumps(legacy_source),'utf8');(legacy_input/'admission.json').write_text(json.dumps({'unknown_ground':[unknown]}),'utf8');legacy_bytes=(legacy_input/'design-surfaces.json').read_bytes()
        legacy=ManualSurfacePanel(owner,legacy_input,out/'legacy-auto-open',backend_script=fixture);legacy.load_snapshot(fc,passages);fid=next(legacy.layers['BUILDING'].getFeatures()).id();legacy.layers['BUILDING'].changeGeometry(fid,QgsGeometry.fromWkt('POLYGON ((500002 3600001,500003 3600001,500003 3600003,500002 3600003,500002 3600001))'))
        assert legacy.update_open_ground();opened=QgsGeometry.unaryUnion([f.geometry() for f in legacy.layers['OPEN_GROUND'].getFeatures()]);mask=QgsGeometry.fromWkt('POLYGON ((500001 3600001,500002 3600001,500002 3600003,500001 3600003,500001 3600001))')
        assert opened.intersection(mask).area()<1e-9 and abs(opened.area()-63)<1e-6,'Automatic open ground filled an active unknown or legacy unreviewed gap'
        numeric_guard_rejected=False
        try:ManualSurfacePanel._valid_open_polygon(QgsGeometry.fromWkt('POLYGON ((0 0,2 2,0 2,2 0,0 0))'))
        except ValueError:numeric_guard_rejected=True
        assert numeric_guard_rejected,'Derived OPEN repair accepted a nonnumeric area change'
        legacy.discard();assert (legacy_input/'design-surfaces.json').read_bytes()==legacy_bytes;report['checks'].append('automatic_open_ground_preserves_legacy_active_unknown_and_original_unreviewed_domain')
        if args.real_input:
            source=args.real_input.resolve();original={name:(source/name).read_bytes() for name in ['design-surfaces.json','admission.json']}
            owner.project_choice.addItem('Native test fixture','TEST');owner.project_choice.setCurrentIndex(owner.project_choice.findData('TEST'))
            script=ROOT/'tools/multisource-routing/manual_surface_review.py' if args.source_ui else package/'engine/cold_runtime/multisource_runtime/manual_surface_review.py'
            real=ManualSurfacePanel(owner,source,out/'real-backend',backend_script=script);real.show();real.start();until(lambda:real.state in {'EDITING','ERROR'},15);assert real.state=='EDITING',real.status.text()
            building=real.layers['BUILDING'];building_fid=next(building.getFeatures()).id();road_bytes=[f.geometry().asWkb() for f in real.layers['ROAD'].getFeatures()];original_open_area=sum(f.geometry().area() for f in real.layers['OPEN_GROUND'].getFeatures())
            shrunk=QgsGeometry.fromWkt('POLYGON ((9 10,12 10,12 14,9 14,9 10))');building.changeGeometry(building_fid,shrunk)
            if json.loads(original['admission.json']).get('status')=='BLOCKED':
                real.review.click();until(lambda:real.state=='EDITING',15);assert real.issues.count()>0 and not real.apply.isEnabled(),'Research evidence was silently accepted before the checkbox'
                report['checks'].append('research_evidence_pending_stays_rejected_until_explicit_native_checkbox_acceptance')
            real.accept_research.setChecked(True);real.review_note.setText('原生回归：按影像核对后接受为研究草案，硬几何检查仍保留。')
            line=QgsFeature(real.layers['ADD'].fields());line.setGeometry(QgsGeometry.fromWkt('LINESTRING (0.5 0.5,6 0.5)'));real.layers['ADD'].addFeature(line)
            real.review.click();until(lambda:real.state in {'EDITING','VALIDATED'},15);assert real.state=='VALIDATED',real.status.text()+' '+real._stdout
            assert abs(sum(f.geometry().area() for f in real.layers['OPEN_GROUND'].getFeatures())-original_open_area-4)<1e-6
            assert building.getFeature(building_fid).geometry().isGeosEqual(shrunk) and [f.geometry().asWkb() for f in real.layers['ROAD'].getFeatures()]==road_bytes
            real.kind.setCurrentIndex(real.kind.findData('OPEN_GROUND'));real.undo.click();assert real.state=='EDITING' and abs(sum(f.geometry().area() for f in real.layers['OPEN_GROUND'].getFeatures())-original_open_area)<1e-6
            real.review.click();until(lambda:real.state=='VALIDATED',15);report['checks'].append('building_shrink_automatically_fills_open_ground_partition_and_native_undo_remains_safe')
            revision=real.revision_directory;proof=json.loads((revision/'revision-proof.json').read_text('utf8'));assert proof['solve_ready'] is False and proof['status']=='VALIDATED_REVISION_AWAITING_PREPARE'
            choice={'accepted_manual_research_geometry':True,'review_note':real.review_note.text()};assert proof['manual_research_geometry_acceptance']==choice
            manifest=json.loads((revision/'revision-manifest.json').read_text('utf8'));assert manifest['manual_research_geometry_acceptance']==choice and 'manual-research-geometry-choice.json' in manifest['files_sha256']
            assert (revision/'revision-manifest.json').is_file() and len(json.loads((revision/'passage-edits.geojson').read_text('utf8'))['features'])==1
            fresh=out/'real-fresh-prepared';apply_request=out/'real-apply-request.json';apply_request.write_text(json.dumps({'action':'APPLY_VALIDATED','project_id':'TEST','manual_revision_directory':str(revision),'input_directory':str(source),'output_directory':str(fresh)}),'utf8')
            process=QProcess();process.setProcessChannelMode(QProcess.MergedChannels);process.start(owner.worker_python(),['-B',str(script),str(apply_request)]);assert process.waitForStarted(3000);until(lambda:process.state()==QProcess.NotRunning,15)
            assert process.exitCode()==0,bytes(process.readAllStandardOutput()).decode('utf8','replace')
            applied=json.loads((fresh/'manual-revision-applied.json').read_text('utf8'));assert applied['status']=='APPLIED_VALIDATED_REVISION' and applied['solve_ready'] is False
            assert applied['manual_research_geometry_acceptance']==choice
            committed=json.loads((fresh/'design-surfaces.json').read_text('utf8'));assert committed['manual_revision']['manual_research_geometry_acceptance']==choice
            assert all(not feature['properties'].get('field_verified',False) and not feature['properties'].get('HUMAN_REVIEWED',False) for feature in committed['layers']['buildings'])
            assert json.loads((fresh/'admission.json').read_text('utf8'))['fixed_assets']==json.loads(original['admission.json'])['fixed_assets']
            report['checks'].append('ui_serialized_revision_passes_real_apply_hash_recheck_and_fresh_admission')
            building.changeGeometry(building_fid,QgsGeometry.fromWkt('POLYGON ((9 7,12 7,12 14,9 14,9 7))'));real.review.click();until(lambda:real.state=='EDITING',15)
            assert any('ROAD_BUILDING' in real.issues.item(i).data(256)['message'] for i in range(real.issues.count())),'Automatic open ground hid a building-road overlap'
            real.auto_open.setChecked(False);opened=real.layers['OPEN_GROUND'];open_fid=next(opened.getFeatures()).id();handdrawn=QgsGeometry.fromWkt('POLYGON ((0 0,1 0,1 1,0 1,0 0))');opened.changeGeometry(open_fid,handdrawn);real.review.click();until(lambda:real.state=='EDITING',15)
            assert opened.getFeature(open_fid).geometry().isGeosEqual(handdrawn),'Disabled automatic update overwrote user-drawn open ground'
            real.auto_open.setChecked(True);report['checks'].append('automatic_open_ground_keeps_building_road_overlap_errors_and_opt_out_preserves_manual_open_faces')
            building=real.layers['BUILDING'];fid=next(building.getFeatures()).id();building.changeGeometry(fid,QgsGeometry.fromWkt('POLYGON ((1 10,5 10,5 14,1 14,1 10))'));real.review.click();until(lambda:real.state=='EDITING',15);assert real.issues.count()>0 and not real.apply.isEnabled()
            assert '固定入户点' in real.issues.item(0).text();real.locate_issue(real.issues.item(0));assert canvas.extent().contains(10,12)
            real.resize(620,520);events();real.findChild(__import__('qgis.PyQt.QtWidgets',fromlist=['QScrollArea']).QScrollArea).ensureWidgetVisible(real.review_note);events();real.grab().save(str(out/'manual-real-backend-rejected.png'));real.discard()
            assert all((source/name).read_bytes()==data for name,data in original.items())
            report['checks'].append('real_backend_export_add_candidate_validates_and_fixed_asset_violation_rejects_without_source_writes')
        if args.preview_fixture:
            source=args.preview_fixture.resolve();script=ROOT/'tools/multisource-routing/manual_surface_review.py' if args.source_ui else package/'engine/cold_runtime/multisource_runtime/manual_surface_review.py'
            pinned=ManualSurfacePanel(owner,source,out/'real-pinned-preview',backend_script=script);pinned.start();until(lambda:pinned.state in {'EDITING','ERROR'},15);assert pinned.state=='EDITING',pinned.status.text()
            assert pinned.layers['OPEN_GROUND'].featureCount()>0,'Pinned preview geometry was lost during EXPORT'
            added=QgsFeature(pinned.layers['ADD'].fields());added.setGeometry(QgsGeometry.fromWkt('LINESTRING (0.5 0.5,6 0.5)'));pinned.layers['ADD'].addFeature(added);added_code=next(pinned.layers['ADD'].getFeatures())['CODE']
            pinned.review.click();until(lambda:pinned.state in {'EDITING','VALIDATED'},15);assert pinned.state=='VALIDATED',pinned._stdout
            manifest=json.loads((pinned.revision_directory/'revision-manifest.json').read_text('utf8'));assert manifest['pending_preview_pin']['sha256']==pinned._pending_preview_sha256
            applied=out/'preview-success-new-prepared';path=out/'preview-success-apply-request.json';path.write_text(json.dumps({'action':'APPLY_VALIDATED','project_id':'TEST','manual_revision_directory':str(pinned.revision_directory),'input_directory':str(source),'output_directory':str(applied)}),'utf8')
            process=QProcess();process.setProcessChannelMode(QProcess.MergedChannels);process.start(owner.worker_python(),['-B',str(script),str(path)]);assert process.waitForStarted(3000);until(lambda:process.state()==QProcess.NotRunning,15)
            assert process.exitCode()==0,bytes(process.readAllStandardOutput()).decode('utf8','replace')
            assert not (applied/'design-surfaces-review-required.json').exists(),'Old pending preview was copied over the successfully applied revision'
            committed=json.loads((applied/'design-surfaces.json').read_text('utf8'));assert committed['manual_revision']['revision_id']==manifest['revision_id']
            reopened=ManualSurfacePanel(owner,applied,out/'reopened-successful-revision',backend_script=script);reopened.start();until(lambda:reopened.state in {'EDITING','ERROR'},15);assert reopened.state=='EDITING',reopened._stdout
            assert reopened._pending_preview_file is None and reopened.layers['ADD'].featureCount()==1 and next(reopened.layers['ADD'].getFeatures())['CODE']==added_code,'Reopened editor lost the committed manual passage or loaded the old preview'
            reopened.discard();report['checks'].append('successful_apply_excludes_old_preview_and_reopened_editor_reads_committed_manual_revision')
            preview=source/'design-surfaces-review-required.json';preview.write_bytes(preview.read_bytes()+b' ')
            fresh=out/'tampered-preview-apply';path=out/'tampered-preview-request.json';path.write_text(json.dumps({'action':'APPLY_VALIDATED','project_id':'TEST','manual_revision_directory':str(pinned.revision_directory),'input_directory':str(source),'output_directory':str(fresh)}),'utf8')
            process=QProcess();process.setProcessChannelMode(QProcess.MergedChannels);process.start(owner.worker_python(),['-B',str(script),str(path)]);assert process.waitForStarted(3000);until(lambda:process.state()==QProcess.NotRunning,15)
            raw=bytes(process.readAllStandardOutput()).decode('utf8','replace');assert process.exitCode()==2 and not (fresh/'design-surfaces.json').exists(),raw
            assert 'PREVIEW' in raw and 'HASH' in raw,raw;pinned.discard()
            report['checks'].append('real_preview_export_is_hash_pinned_and_tampered_preview_apply_rejects_without_solve_surface')
        if args.pending_input:
            source=args.pending_input.resolve();original={name:(source/name).read_bytes() for name in ['design-surfaces.json','admission.json','design-surfaces-review-required.json'] if (source/name).is_file()}
            owner.project_choice.setCurrentIndex(owner.project_choice.findData('Plan'));script=ROOT/'tools/multisource-routing/manual_surface_review.py' if args.source_ui else package/'engine/cold_runtime/multisource_runtime/manual_surface_review.py'
            pending=ManualSurfacePanel(owner,source,out/'actual-plan-pending',backend_script=script);pending.show();pending.start();until(lambda:pending.state in {'EDITING','ERROR'},20);assert pending.state=='EDITING',pending.status.text()+' '+pending._stdout
            owner_count=sum(bool(feature['owner_code']) for feature in pending.layers['BUILDING'].getFeatures());report['pending_default_state']={'input_directory':str(source),'editable_layers':len(pending.layers),'building_owner_count':owner_count,'building_layer_faces':pending.layers['BUILDING'].featureCount(),'auto_open':pending.auto_open.isChecked(),'research_accept':pending.accept_research.isChecked()}
            assert len(pending.layers)==5 and pending.auto_open.isChecked() and not pending.accept_research.isChecked()
            if args.expected_pending_owners is not None:assert owner_count==args.expected_pending_owners,report['pending_default_state']
            pending.resize(860,780);events();pending.grab().save(str(out/'plan-manual-edit-start.png'))
            window.resize(1280,720);owner.wb.hide();owner.wb.map_guide.hide();window.show();canvas.setDestinationCrs(pending.layers['BUILDING'].crs());canvas.setLayers(list(pending.layers.values()));extent=None
            for layer in pending.layers.values():
                if layer.featureCount():
                    if extent is None:extent=QgsRectangle(layer.extent())
                    else:extent.combineExtentWith(layer.extent())
            assert extent is not None;extent.grow(max(extent.width(),extent.height())*.04);canvas.setExtent(extent);canvas.refresh()
            for _ in range(12):events()
            until(lambda:not canvas.isDrawing(),15);canvas.grab().save(str(out/'plan-manual-native-map.png'))
            pending.review.click();until(lambda:pending.state in {'EDITING','ERROR'},20);assert pending.state=='EDITING' and pending.issues.count()>0 and not pending.apply.isEnabled(),pending._stdout
            pending.accept_research.setChecked(True);pending.review_note.setText('已按影像接受为研究草案；固定点和道路硬约束仍需满足。');pending.review.click();until(lambda:pending.state in {'EDITING','ERROR'},20)
            assert pending.state=='EDITING' and pending.issues.count()>0 and not pending.apply.isEnabled(),pending._stdout
            for feature in pending.layers['OPEN_GROUND'].getFeatures():assert feature.geometry().isGeosValid(),'Automatic OPEN geometry became invalid on the actual draft'
            if args.expected_pending_hard_issues is not None:assert pending.issues.count()==args.expected_pending_hard_issues,[(pending.issues.item(i).data(256).get('CODE'),pending.issues.item(i).data(256).get('message')) for i in range(pending.issues.count())]
            report['actual_plan_pending_issues']=[pending.issues.item(index).data(256) for index in range(pending.issues.count())]
            for index in range(pending.issues.count()):
                issue=pending.issues.item(index).data(256);pending.locate_issue(pending.issues.item(index))
                if issue.get('geometry',{}).get('type')=='Point':assert canvas.extent().contains(*issue['geometry']['coordinates'])
            pending.grab().save(str(out/'plan-manual-noop-rejected.png'));pending.discard();assert all((source/name).read_bytes()==data for name,data in original.items())
            report['checks'].append('actual_latest_plan_pending_loads_for_edit_but_noop_stays_rejected_with_source_bytes_unchanged')
        report['status']='PASS';report['warnings']=warnings
    except Exception as exc:report.update(status='FAIL',error=str(exc));raise
    finally:
        if controller:controller.discard()
        (out/'manual-ui-check.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),'utf8');print(json.dumps(report,ensure_ascii=False),flush=True)
        plugin.unload();project.clear();window.close();app.processEvents();gc.collect();app.exitQgis()
    return 0


if __name__=='__main__':raise SystemExit(main())
