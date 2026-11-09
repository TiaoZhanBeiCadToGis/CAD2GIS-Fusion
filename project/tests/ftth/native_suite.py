"""Real QGIS/GPKG tests; run with python-qgis-ltr.bat, no user projects."""
import os,sys,unittest,tempfile,sqlite3
from pathlib import Path
from contextlib import closing
os.environ['QT_QPA_PLATFORM']='offscreen'
ROOT=Path(__file__).resolve().parents[3];sys.path.insert(0,os.environ.get('FTTH_TEST_ENGINE',str(ROOT/'project')))
from qgis.core import QgsApplication,QgsProject,QgsGeometry,QgsPointXY
app=QgsApplication([],False);app.initQgis()


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='fw-ftth-',dir='C:/Users/ssss/AppData/Local/Temp')
        self.project=QgsProject();self.ws=None

    def tearDown(self):
        if self.ws:self.ws.close(discard=True)
        self.project.clear();self.ws=None
        self.temp.cleanup()

    def create(self):
        from cad2gis.ftth.workspace import Workspace
        self.ws=Workspace.create(Path(self.temp.name)/'work',self.project,'EPSG:32629')
        return self.ws

    def test_blank_workspace_has_eight_schema_layers_and_persistent_relations(self):
        w=self.create();self.assertEqual(set(w.layers),{'SITE','BOITE','PTECH','IMB','CABLE','INFRASTRUCTURE','ZPM','ZNRO'})
        self.assertEqual(sum(len(w.schema[r]) for r in w.layers),141)
        self.assertTrue(all(l.isValid() and l.isEditable() for l in w.layers.values()))
        self.assertTrue(w.relations.isValid());w.save();folder=w.directory
        self.ws.close(discard=True);self.ws=None;self.project.clear()
        from cad2gis.ftth.workspace import Workspace
        self.ws=Workspace.open(folder,self.project);self.assertEqual(self.ws.crs.authid(),'EPSG:32629')

    def test_create_refuses_existing_directory_without_touching_it(self):
        self.create();marker=self.ws.directory/'keep.txt';marker.write_text('keep')
        from cad2gis.ftth.workspace import Workspace
        with self.assertRaises(FileExistsError):Workspace.create(self.ws.directory,self.project,'EPSG:32629')
        self.assertEqual(marker.read_text(),'keep')

    def test_invalid_crs_does_not_create_workspace(self):
        from cad2gis.ftth.workspace import Workspace
        target=Path(self.temp.name)/'invalid'
        with self.assertRaises(ValueError):Workspace.create(target,self.project,'not-a-crs')
        self.assertFalse(target.exists())

    def point(self,x=0,y=0):return QgsGeometry.fromPointXY(QgsPointXY(500000+x,3600000+y))
    def line(self,length=20):return QgsGeometry.fromPolylineXY([QgsPointXY(500000,3600000),QgsPointXY(500000+length,3600000)])

    def test_engineering_command_undo_redo_spans_layers_and_state(self):
        w=self.create()
        with w.command('一次工程操作'):
            w.add_object('BOITE',self.point())
            w.add_object('CABLE',self.line())
        self.assertEqual(w.layers['BOITE'].featureCount(),1);self.assertEqual(w.layers['CABLE'].featureCount(),1)
        w.undo();self.assertEqual(w.layers['BOITE'].featureCount(),0);self.assertEqual(w.layers['CABLE'].featureCount(),0);self.assertEqual(w.states.featureCount(),0)
        w.redo();self.assertEqual(w.layers['BOITE'].featureCount(),1);self.assertEqual(w.layers['CABLE'].featureCount(),1)

    def test_failed_command_rolls_back_all_touched_layers(self):
        w=self.create()
        with self.assertRaisesRegex(RuntimeError,'injected'):
            with w.command('失败注入'):
                w.add_object('BOITE',self.point());w.add_object('CABLE',self.line());raise RuntimeError('injected')
        self.assertEqual(w.layers['BOITE'].featureCount(),0);self.assertEqual(w.layers['CABLE'].featureCount(),0);self.assertEqual(w.journal.featureCount(),0)

    def test_native_geometry_edit_and_native_undo_keep_length_consistent(self):
        w=self.create();uid=w.add_object('CABLE',self.line());layer=w.layers['CABLE'];fid=w.object(uid)[1].id()
        layer.beginEditCommand('QGIS原生顶点编辑');self.assertTrue(layer.changeGeometry(fid,self.line(30)));layer.endEditCommand()
        self.assertAlmostEqual(float(w.object(uid)[1]['LONGUEUR']),30,places=2)
        layer.undoStack().undo();self.assertAlmostEqual(w.object(uid)[1].geometry().length(),20,places=2);self.assertAlmostEqual(float(w.object(uid)[1]['LONGUEUR']),20,places=2)
        w.redo();self.assertAlmostEqual(w.object(uid)[1].geometry().length(),30,places=2);self.assertAlmostEqual(float(w.object(uid)[1]['LONGUEUR']),30,places=2)

    def test_provider_commit_failure_does_not_partially_save_other_layers(self):
        from qgis.core import QgsVectorLayer
        w=self.create();w.add_object('BOITE',self.point());w.add_object('CABLE',self.line())
        path=w.directory/'engineering.gpkg'
        with closing(sqlite3.connect(path)) as conn:conn.execute("CREATE TRIGGER ftth_test_fail BEFORE INSERT ON CABLE BEGIN SELECT RAISE(ABORT,'injected-provider-failure'); END")
        with self.assertRaises(RuntimeError):w.save()
        for role in ('BOITE','CABLE'):
            check=QgsVectorLayer(str(path)+'|layername='+role,role,'ogr');self.assertEqual(check.featureCount(),0);check=None
            self.assertEqual(w.layers[role].featureCount(),1)
        with closing(sqlite3.connect(path)) as conn:conn.execute('DROP TRIGGER ftth_test_fail')
        w.save()

    def test_device_rename_move_and_delete_preserve_explicit_endpoints(self):
        w=self.create();a=w.place_device('SITE','PM',self.point());b=w.place_device('BOITE','PBO',self.point(20),attrs={'CAPACITE':16})
        c=w.add_object('CABLE',self.line());w.bind('CABLE_START',c,a);w.bind('CABLE_END',c,b)
        w.rename(b,'MY-PBO');self.assertEqual(w.object(c)[1]['EXTREMITE'],'MY-PBO')
        w.move(b,self.point(25));self.assertAlmostEqual(w.object(c)[1].geometry().asPolyline()[-1].x(),500025);self.assertAlmostEqual(float(w.object(c)[1]['LONGUEUR']),25,places=2)
        w.undo();self.assertAlmostEqual(w.object(c)[1].geometry().length(),20)
        with self.assertRaises(ValueError):w.remove(b)
        self.assertEqual(w.layers['BOITE'].featureCount(),1)

    def test_fixed_device_rejects_move_without_partial_changes(self):
        w=self.create();b=w.place_device('BOITE','PBO',self.point(),fixed=True)
        with self.assertRaises(ValueError):w.move(b,self.point(10))
        self.assertAlmostEqual(w.object(b)[1].geometry().asPoint().x(),500000)

    def test_source_declared_length_is_not_overwritten(self):
        w=self.create();c=w.add_object('CABLE',self.line(),{'LONGUEUR':42},state={'basis':'LEGACY_DECLARED_UNVERIFIED'})
        w.move(c,self.line(30));self.assertEqual(float(w.object(c)[1]['LONGUEUR']),42);self.assertTrue(w.state(c)['length_needs_review'])

    def test_relation_types_and_building_entry_are_checked(self):
        w=self.create();imb=w.place_device('IMB','建筑需求',self.point(),attrs={'NB_LOC_TOT':8});box=w.place_device('BOITE','PBO',self.point(1));box2=w.place_device('BOITE','PBO',self.point(2))
        w.bind('BUILDING_SERVICE',imb,box,data={'is_entry':True,'units':4});w.bind('BUILDING_SERVICE',imb,box2,data={'is_entry':False,'units':4})
        self.assertEqual(w.object(imb)[1]['BPE_CODE'],w.object(box)[1]['CODE'])
        with self.assertRaises(ValueError):w.bind('BOX_SUPPORT',box,imb)
        w.rename(box,'BOX-ENTRY');self.assertEqual(w.object(imb)[1]['BPE_CODE'],'BOX-ENTRY')

    def test_native_edit_of_fixed_device_is_reverted_without_uncaught_qt_exception(self):
        w=self.create();uid=w.place_device('BOITE','PBO',self.point(),fixed=True);layer=w.layers['BOITE'];fid=w.object(uid)[1].id();errors=[];previous=sys.excepthook
        sys.excepthook=lambda *args:errors.append(str(args[1]))
        try:
            layer.beginEditCommand('原生移动固定点');layer.changeGeometry(fid,self.point(5));layer.endEditCommand()
        finally:sys.excepthook=previous
        self.assertFalse(errors);self.assertEqual(w.object(uid)[1].geometry().asPoint().x(),500000)

    def test_multiple_carriers_are_ordered_and_split_without_duplicating_cables(self):
        w=self.create();a=w.place_device('SITE','PM',self.point());b=w.place_device('BOITE','PBO',self.point(20));p0=w.place_device('PTECH','手孔',self.point());p1=w.place_device('PTECH','手孔',self.point(10));p2=w.place_device('PTECH','手孔',self.point(20))
        c1=w.draw_carrier(self.line(10),start=p0,end=p1,mode='UNDERGROUND')
        c2=w.draw_carrier(QgsGeometry.fromPolylineXY([QgsPointXY(500010,3600000),QgsPointXY(500020,3600000)]),start=p1,end=p2,mode='UNDERGROUND')
        cable=w.draw_cable(a,b,[c2,c1],capacity=24,mode='UNDERGROUND');self.assertAlmostEqual(w.object(cable)[1].geometry().length(),20)
        from cad2gis.ftth.workspace import plain
        uses=[r for r in w.related(cable) if r['kind']=='CABLE_CARRIER'];self.assertEqual(len(uses),2);self.assertIsNone(plain(w.object(cable)[1]['CODE_INFRA']))
        split=w.split_carrier(c1,self.point(5));self.assertEqual(w.layers['CABLE'].featureCount(),1);self.assertEqual(w.layers['INFRASTRUCTURE'].featureCount(),3)
        uses=[r for r in w.related(cable) if r['kind']=='CABLE_CARRIER'];self.assertEqual(len(uses),3)
        w.undo();self.assertEqual(w.layers['INFRASTRUCTURE'].featureCount(),2);self.assertEqual(len([r for r in w.related(cable) if r['kind']=='CABLE_CARRIER']),2)

    def test_disconnected_or_incompatible_carriers_do_not_create_half_a_cable(self):
        w=self.create();a=w.place_device('SITE','PM',self.point());b=w.place_device('BOITE','PBO',self.point(20));infra=w.draw_carrier(self.line(10),mode='AERIAL')
        with self.assertRaises(ValueError):w.draw_cable(a,b,[infra],capacity=24,mode='UNDERGROUND')
        self.assertEqual(w.layers['CABLE'].featureCount(),0)

    def test_intake_is_a_copy_with_stable_identity_and_idempotent_reimport(self):
        from qgis.core import QgsVectorLayer,QgsField,QgsFeature
        from qgis.PyQt.QtCore import QVariant
        source=QgsVectorLayer('Point?crs=EPSG:32629','现场箱盒','memory');source.dataProvider().addAttributes([QgsField('my_code',QVariant.String)]);source.updateFields();f=QgsFeature(source.fields());f['my_code']='SOURCE-PBO';f.setGeometry(self.point());source.dataProvider().addFeatures([f])
        before=bytes(next(source.getFeatures()).geometry().asWkb());w=self.create();mapping={'BOITE':{'CODE':'my_code'}}
        result=w.import_layers({'BOITE':source},field_map=mapping,source_kind='CANDIDATE')
        self.assertEqual(result['created'],1);uid=str(next(w.layers['BOITE'].getFeatures())['fw_uuid']);self.assertTrue(w.state(uid)['fixed'])
        again=w.import_layers({'BOITE':source},field_map=mapping,source_kind='CANDIDATE');self.assertEqual(again['created'],0);self.assertEqual(again['skipped'],1)
        self.assertEqual(bytes(next(source.getFeatures()).geometry().asWkb()),before);w.save()

    def test_intake_duplicate_codes_are_rejected_before_any_insert(self):
        from qgis.core import QgsVectorLayer,QgsField,QgsFeature
        from qgis.PyQt.QtCore import QVariant
        source=QgsVectorLayer('Point?crs=EPSG:32629','duplicate','memory');source.dataProvider().addAttributes([QgsField('CODE',QVariant.String)]);source.updateFields()
        for x in (0,10):
            f=QgsFeature(source.fields());f['CODE']='DUP';f.setGeometry(self.point(x));source.dataProvider().addFeatures([f])
        w=self.create()
        with self.assertRaises(ValueError):w.import_layers({'BOITE':source})
        self.assertEqual(w.layers['BOITE'].featureCount(),0)

    def test_zone_root_and_checks_are_not_silently_guessed(self):
        from qgis.core import QgsRectangle
        w=self.create();pm=w.place_device('SITE','PM',self.point());z=w.draw_zone('ZPM',QgsGeometry.fromRect(QgsRectangle(499990,3599990,500030,3600030)),pm)
        self.assertEqual(w.object(z)[1]['REF_SRO'],w.object(pm)[1]['CODE'])
        cable=w.add_object('CABLE',self.line());issues=w.checks();self.assertTrue(any(r['object_uuid']==cable and r['code']=='CABLE_ENDPOINT_MISSING' for r in issues))

    def test_native_delete_cannot_bypass_referenced_object_protection(self):
        w=self.create();a=w.place_device('SITE','PM',self.point());b=w.place_device('BOITE','PBO',self.point(20));c=w.add_object('CABLE',self.line());w.bind('CABLE_END',c,b);layer=w.layers['BOITE']
        layer.beginEditCommand('原生删除');layer.deleteFeature(w.object(b)[1].id());layer.endEditCommand()
        self.assertEqual(w.object(b)[0],'BOITE');self.assertEqual(w.object(c)[1]['EXTREMITE'],w.object(b)[1]['CODE'])

    def test_native_uuid_change_is_rejected_without_losing_the_object(self):
        w=self.create();a=w.place_device('BOITE','PBO',self.point());layer=w.layers['BOITE'];f=w.object(a)[1]
        layer.beginEditCommand('原生改身份');layer.changeAttributeValue(f.id(),layer.fields().indexFromName('fw_uuid'),'tampered');layer.endEditCommand()
        self.assertEqual(str(w.object(a)[1]['fw_uuid']),a)

    def test_export_preserves_multi_carrier_relations_and_blocks_lossy_formal_delivery(self):
        w=self.create();a=w.place_device('SITE','PM',self.point());b=w.place_device('BOITE','PBO',self.point(20));x=w.draw_carrier(self.line(10));y=w.draw_carrier(QgsGeometry.fromPolylineXY([QgsPointXY(500010,3600000),QgsPointXY(500020,3600000)]));c=w.draw_cable(a,b,[x,y],capacity=24)
        with self.assertRaises(ValueError):w.export_package(Path(self.temp.name)/'formal',strict=True)
        out=w.export_package(Path(self.temp.name)/'draft',strict=False)
        import json
        result=json.loads((out/'relations.json').read_text('utf8'));self.assertEqual(len([r for r in result['relations'] if r['kind']=='CABLE_CARRIER']),2)

    def test_ui_uses_native_digitizing_and_domain_commands(self):
        from qgis.PyQt.QtWidgets import QMainWindow
        from qgis.gui import QgsMapCanvas,QgsAdvancedDigitizingDockWidget
        from qgis.core import QgsFeature
        from types import SimpleNamespace
        from qgis_plugin.cad2gis_design.ftth.dock import FtthDock
        main=QMainWindow();canvas=QgsMapCanvas(main);cad=QgsAdvancedDigitizingDockWidget(canvas)
        iface=SimpleNamespace(mainWindow=lambda:main,mapCanvas=lambda:canvas,cadDockWidget=lambda:cad,setActiveLayer=lambda l:canvas.setCurrentLayer(l))
        dock=FtthDock(iface,project=self.project);dock.set_workspace(self.create());dock.role.setCurrentIndex(dock.role.findData('BOITE'));dock.start_device()
        f=QgsFeature();f.setGeometry(self.point());dock.tool.digitizingCompleted.emit(f)
        self.assertEqual(self.ws.layers['BOITE'].featureCount(),1);dock.undo();self.assertEqual(self.ws.layers['BOITE'].featureCount(),0)
        dock.stop_tool();dock.detach_workspace();dock.deleteLater();main.deleteLater()

    def test_save_rejects_native_duplicate_codes_and_invalid_values_without_losing_buffers(self):
        w=self.create();a=w.place_device('BOITE','PBO',self.point());b=w.place_device('BOITE','PBO',self.point(20));layer=w.layers['BOITE']
        layer.beginEditCommand('表格改成重复编号');layer.changeAttributeValue(w.object(b)[1].id(),layer.fields().indexFromName('CODE'),w.object(a)[1]['CODE']);layer.endEditCommand()
        with self.assertRaises(ValueError):w.save()
        self.assertEqual(layer.featureCount(),2);w.rename(b,'DISTINCT')
        layer.beginEditCommand('表格负容量');layer.changeAttributeValue(w.object(a)[1].id(),layer.fields().indexFromName('CAPACITE'),-3);layer.endEditCommand()
        with self.assertRaises(ValueError):w.save()
        self.assertEqual(w.object(a)[1]['CAPACITE'],-3)

    def test_native_manual_length_requires_explicit_basis_before_save(self):
        w=self.create();c=w.add_object('CABLE',self.line());layer=w.layers['CABLE']
        layer.beginEditCommand('表格手填长度');layer.changeAttributeValue(w.object(c)[1].id(),layer.fields().indexFromName('LONGUEUR'),99);layer.endEditCommand()
        with self.assertRaises(ValueError):w.save()
        w.set_properties(c,{'LONGUEUR':99},reason='实测记录');w.save();self.assertEqual(w.state(c)['basis'],'MANUAL_DECLARED')

    def test_dock_close_cannot_silently_discard_and_can_switch_after_save(self):
        from qgis.PyQt.QtWidgets import QMainWindow
        from qgis.gui import QgsMapCanvas,QgsAdvancedDigitizingDockWidget
        from types import SimpleNamespace
        from qgis_plugin.cad2gis_design.ftth.dock import FtthDock
        main=QMainWindow();canvas=QgsMapCanvas(main);cad=QgsAdvancedDigitizingDockWidget(canvas)
        iface=SimpleNamespace(mainWindow=lambda:main,mapCanvas=lambda:canvas,cadDockWidget=lambda:cad,setActiveLayer=lambda l:canvas.setCurrentLayer(l))
        dock=FtthDock(iface,project=self.project);w=self.create();dock.set_workspace(w);w.place_device('BOITE','PBO',self.point())
        with self.assertRaises(ValueError):dock.close_workspace(decision='cancel')
        self.assertIs(dock.ws,w);dock.close_workspace(decision='save');self.assertIsNone(dock.ws);self.assertTrue(w.closed)
        dock.deleteLater();main.deleteLater()

    def test_native_save_actions_are_guarded_only_for_workspace_layers(self):
        from qgis.PyQt.QtWidgets import QAction
        from qgis.PyQt.QtCore import QObject,pyqtSignal
        from types import SimpleNamespace
        from qgis_plugin.cad2gis_design.ftth.save_guard import SaveGuard
        class Signals(QObject):currentLayerChanged=pyqtSignal(object)
        signals=Signals();actions=[QAction(n,None) for n in ('save','all','toggle')];current=[None]
        iface=SimpleNamespace(currentLayerChanged=signals.currentLayerChanged,activeLayer=lambda:current[0],actionSaveActiveLayerEdits=lambda:actions[0],actionSaveAllEdits=lambda:actions[1],actionToggleEditing=lambda:actions[2])
        w=self.create();guard=SaveGuard(iface,w);current[0]=w.layers['BOITE'];signals.currentLayerChanged.emit(current[0]);self.assertFalse(actions[0].isEnabled());self.assertFalse(actions[2].isEnabled())
        actions[0].setEnabled(True);self.assertFalse(actions[0].isEnabled())
        w.place_device('BOITE','PBO',self.point());self.assertFalse(actions[1].isEnabled());current[0]=None;signals.currentLayerChanged.emit(None);self.assertTrue(actions[0].isEnabled());self.assertFalse(actions[1].isEnabled())
        guard.dispose();self.assertTrue(actions[1].isEnabled())

    def test_reopening_saved_qgis_project_adopts_workspace_layers_without_duplicates(self):
        w=self.create();w.place_device('BOITE','PBO',self.point());path=w.save();folder=w.directory;w.close(discard=True);self.ws=None;self.project.clear();self.assertTrue(self.project.read(str(path)))
        from cad2gis.ftth.workspace import Workspace
        self.ws=Workspace.open(folder,self.project)
        owned=[l for l in self.project.mapLayers().values() if l.customProperty('fiberweave/ftth_role','')]
        self.assertEqual(len(owned),11);self.assertEqual(self.ws.layers['BOITE'].featureCount(),1)

    def test_edit_checks_expose_moved_carrier_and_incorrect_box_support(self):
        w=self.create();a=w.place_device('SITE','PM',self.point());b=w.place_device('BOITE','PBO',self.point(20));p=w.place_device('PTECH','手孔',self.point(25));x=w.draw_carrier(self.line());c=w.draw_cable(a,b,[x],capacity=24);w.bind('BOX_SUPPORT',b,p)
        w.move(x,QgsGeometry.fromPolylineXY([QgsPointXY(500000,3600005),QgsPointXY(500020,3600005)]));codes={r['code'] for r in w.checks()}
        self.assertIn('CABLE_CARRIER_GEOMETRY_MISMATCH',codes);self.assertIn('BOX_SUPPORT_POSITION_MISMATCH',codes)

    def test_plugin_entry_registers_and_opens_actual_native_dock(self):
        import importlib.util,types
        from unittest.mock import patch
        from qgis.PyQt.QtWidgets import QMainWindow,QMessageBox
        from qgis.gui import QgsMapCanvas,QgsAdvancedDigitizingDockWidget
        package=types.ModuleType('_ftth_entry_test');package.__path__=[str(ROOT/'project/qgis_plugin/fiberweave')];sys.modules[package.__name__]=package
        spec=importlib.util.spec_from_file_location(package.__name__+'.ftth_extension',ROOT/'project/qgis_plugin/fiberweave/ftth_extension.py');module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        main=QMainWindow();canvas=QgsMapCanvas(main);cad=QgsAdvancedDigitizingDockWidget(canvas);actions=[]
        iface=types.SimpleNamespace(mainWindow=lambda:main,mapCanvas=lambda:canvas,cadDockWidget=lambda:cad,setActiveLayer=lambda l:canvas.setCurrentLayer(l),addPluginToMenu=lambda _,action:actions.append(action),addToolBarIcon=lambda _:None,removePluginMenu=lambda _,action:actions.remove(action),removeToolBarIcon=lambda _:None,addDockWidget=main.addDockWidget,removeDockWidget=main.removeDockWidget)
        plugin=types.SimpleNamespace(iface=iface,MENU='FTTH Test');module.register_ftth(plugin);self.assertEqual(len(actions),1)
        import importlib
        bootstrap=importlib.import_module(package.__name__+'.bootstrap');prepare=bootstrap.prepare_engine_imports
        # Before installation, explicitly route the real bootstrap to this
        # checkout's engine. Post-install smoke uses the installed engine itself.
        with patch.object(bootstrap,'prepare_engine_imports',side_effect=lambda:prepare(str(ROOT/'project'))),patch.object(QMessageBox,'warning') as warning:plugin.ftth_extension.show();warning.assert_not_called()
        self.assertIsNotNone(plugin.ftth_extension.dock);module.unregister_ftth(plugin);self.assertEqual(actions,[]);canvas.stopRendering();main.close();main.deleteLater();app.processEvents()

    def test_import_uuid_collision_rejects_distinct_source_before_any_insert(self):
        from qgis.core import QgsVectorLayer,QgsFeature,QgsField
        from qgis.PyQt.QtCore import QVariant
        w=self.create();uid=w.place_device('BOITE','PBO',self.point(),attrs={'CODE':'EXISTING'})
        source=QgsVectorLayer('Point?crs=EPSG:32629','distinct source','memory');source.dataProvider().addAttributes([QgsField('CODE',QVariant.String),QgsField('fw_uuid',QVariant.String)]);source.updateFields()
        for code,identity,x in [('NEW','11111111-1111-4111-8111-111111111111',50),('DISTINCT',uid,100)]:
            f=QgsFeature(source.fields());f['CODE']=code;f['fw_uuid']=identity;f.setGeometry(self.point(x));source.dataProvider().addFeatures([f])
        with self.assertRaises(ValueError):w.import_layers({'BOITE':source})
        self.assertEqual(w.layers['BOITE'].featureCount(),1);self.assertEqual(w.object(uid)[1]['CODE'],'EXISTING')

    def fill_required(self,w,uid):
        role,f=w.object(uid);values={n:(1 if d['type']!='Text' else 'DECLARED_TEST_VALUE') for n,d in w.schema[role].items() if d.get('required') and (f[n] is None or getattr(f[n],'isNull',lambda:False)() or f[n]=='')}
        values.pop('LONGUEUR',None)
        if values:w.set_properties(uid,values)

    def test_strict_export_blocks_unreviewed_length_and_native_integrity_errors(self):
        w=self.create();uid=w.add_object('INFRASTRUCTURE',self.line(),{'LONGUEUR':42},state={'basis':'LEGACY_DECLARED_UNVERIFIED'});self.fill_required(w,uid);w.move(uid,self.line(30))
        with self.assertRaises(ValueError):w.export_package(Path(self.temp.name)/'unreviewed',strict=True)
        layer=w.layers['INFRASTRUCTURE'];layer.beginEditCommand('原生手填长度');layer.changeAttributeValue(w.object(uid)[1].id(),layer.fields().indexFromName('LONGUEUR'),99);layer.endEditCommand()
        with self.assertRaises(ValueError):w.export_package(Path(self.temp.name)/'unverified',strict=True)
        self.assertTrue(w.export_package(Path(self.temp.name)/'research',strict=False).exists())

    def test_area_checks_locate_uncovered_multiple_and_conflicting_hierarchy(self):
        from qgis.core import QgsRectangle
        w=self.create();nro=w.place_device('SITE','NRO',self.point(-5));other=w.place_device('SITE','NRO',self.point(-10));pm=w.place_device('SITE','PM',self.point());w.bind('NRO',pm,nro)
        z1=w.draw_zone('ZPM',QgsGeometry.fromRect(QgsRectangle(499990,3599990,500030,3600030)),pm);z2=w.draw_zone('ZPM',QgsGeometry.fromRect(QgsRectangle(500000,3599990,500040,3600030)),pm)
        outer=w.draw_zone('ZNRO',QgsGeometry.fromRect(QgsRectangle(499980,3599980,500050,3600040)),other);w.bind('AREA',z1,outer)
        imb=w.place_device('IMB','建筑需求',self.point(100,100));w.bind('AREA',imb,z1);w.bind('AREA',imb,z2)
        issues=w.checks();codes={r['code'] for r in issues}
        self.assertTrue({'AREA_OUTSIDE_ASSIGNED_ZONE','MULTIPLE_AREA_ASSIGNMENTS','ZONE_HIERARCHY_CONFLICT','ZONE_COVERAGE_MISSING','ZONE_GEOMETRY_OVERLAP'}<=codes)
        self.assertTrue(any(r['object_uuid']==imb and r['code']=='MULTIPLE_AREA_ASSIGNMENTS' for r in issues))


if __name__=='__main__':
    suite=unittest.defaultTestLoader.loadTestsFromNames(sys.argv[1:],sys.modules[__name__]) if len(sys.argv)>1 else unittest.defaultTestLoader.loadTestsFromTestCase(WorkspaceTests)
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    app.exitQgis();sys.exit(0 if result.wasSuccessful() else 1)
