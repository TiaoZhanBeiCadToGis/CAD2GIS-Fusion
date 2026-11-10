"""Native integration smoke for generic projects; isolated registry + QProcess."""
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
HERE = Path(__file__).resolve().parent
OUT = Path(os.environ.get('GENERIC_UI_TEST_OUTPUT', str(Path(tempfile.gettempdir()) / 'generic-ui-tests')))


def panel_module():
    package = '_generic_panel_smoke'
    if package + '.multisource' in sys.modules:
        return sys.modules[package + '.multisource']
    parent = ModuleType(package)
    parent.__path__ = [str(Path(os.environ['APPDATA']) / 'QGIS/QGIS3/profiles/default/python/plugins/fiberweave/engine/qgis_plugin/cad2gis_design/workbench')]
    sys.modules[package] = parent
    for name, filename in [('generic_project', 'generic_project_panel.py'), ('multisource', 'multisource_panel.py')]:
        spec = importlib.util.spec_from_file_location(package + '.' + name, HERE / filename)
        loaded = importlib.util.module_from_spec(spec); sys.modules[spec.name] = loaded; spec.loader.exec_module(loaded)
    return loaded


class GenericPanelTests(unittest.TestCase):
    def test_upstream_policy_is_visible_frozen_and_never_guessed_from_missing_data(self):
        path=self.manifest();self.panel.register_project(path)
        self.assertEqual(self.panel.source_upstream_policy.currentData(),'STRICT_VERIFIED')
        self.assertFalse(self.panel.source_upstream_policy.isEnabled())
        self.assertFalse(self.panel.source_upstream_policy.isHidden())
        data=json.loads(path.read_text('utf8'));data['config']['source_upstream_policy']='PRESERVE_PENDING_CONTEXT'
        path.write_text(json.dumps(data),'utf8');self.panel.register_project(path)
        self.assertEqual(self.panel.source_upstream_policy.currentData(),'PRESERVE_PENDING_CONTEXT')
        self.assertIn('概算只含本次设计',self.panel.source_upstream_policy.currentText())
        self.assertIn('待核背景',self.panel.source_note.text())
        self.assertFalse(self.panel.source_upstream_policy.isEnabled())

    def test_invalid_upstream_policy_cannot_be_cleared_by_empty_import_blockers(self):
        path=self.manifest();data=json.loads(path.read_text('utf8'))
        data['config']['source_upstream_policy']='AUTO_HIDE_MISSING'
        path.write_text(json.dumps(data),'utf8');self.panel.register_project(path)
        self.assertTrue(any('INVALID_SOURCE_UPSTREAM_POLICY'in item for item in self.panel._generic_blocking_issues))
        self.assertFalse(self.panel.solve.isEnabled())
        self.assertIsNone(self.panel.source_upstream_policy.currentData())
        self.assertIn('口径无效',self.panel.source_note.text())

    def test_generic_loading_keeps_source_context_group_separate_from_business(self):
        from qgis.core import QgsProject,QgsVectorLayer,QgsCoordinateReferenceSystem,QgsReferencedRectangle,QgsRectangle
        path=self.manifest();value=json.loads(path.read_text('utf8'));value['config']['source_upstream_policy']='PRESERVE_PENDING_CONTEXT'
        path.write_text(json.dumps(value),'utf8');self.panel.register_project(path)
        job=self.root/'context-job';job.mkdir();crs=QgsCoordinateReferenceSystem('EPSG:32748')
        self.panel.output=job
        self.wb.canvas=SimpleNamespace(mapSettings=lambda:SimpleNamespace(destinationCrs=lambda:crs),setExtent=lambda value:None,refresh=lambda:None)
        source=QgsProject();source.setCrs(crs)
        group=source.layerTreeRoot().addGroup('本次设计标准八层')
        background_group=source.layerTreeRoot().addGroup('既有上联 · 待核背景 · 不计本次设计概算')
        for role,destination in [('IMB',group),('SOURCE_UPSTREAM_SITE',background_group)]:
            file=job/(role+'.geojson');file.write_text(json.dumps(dict(type='FeatureCollection',crs=dict(type='name',properties=dict(name='EPSG:32748')),
                features=[dict(type='Feature',properties=dict(CODE=role),geometry=dict(type='Point',coordinates=[500000,9000000]))])),'utf8')
            layer=QgsVectorLayer(str(file),role,'ogr');self.assertTrue(layer.isValid())
            if role.startswith('SOURCE_UPSTREAM_'):layer.setCustomProperty('fiberweave/source_context',True)
            source.addMapLayer(layer,False);destination.addLayer(layer)
        source.viewSettings().setDefaultViewExtent(QgsReferencedRectangle(QgsRectangle(499990,8999990,500010,9000010),crs))
        self.assertTrue(source.write(str(job/'候选_COST.qgz')));source.clear();del source,layer,group,background_group,destination
        verifier=SimpleNamespace(verify_native_export=lambda *args,**kwargs:{'native_export_verified':True})
        with patch.dict(sys.modules,{'cad2gis':ModuleType('cad2gis'),'cad2gis.design':ModuleType('cad2gis.design'),
            'cad2gis.design.multisource_routing_job':verifier}):
            self.panel.load_project('results')
        project=QgsProject.instance()
        try:
            business=project.layerTreeRoot().findGroup('本次设计标准八层')
            background=project.layerTreeRoot().findGroup('既有上联 · 待核背景 · 不计本次设计概算')
            self.assertIsNotNone(business);self.assertIsNotNone(background)
            self.assertEqual([node.layer().name()for node in business.findLayers()],['IMB'])
            self.assertEqual([node.layer().name()for node in background.findLayers()],['SOURCE_UPSTREAM_SITE'])
            self.assertTrue(background.findLayers()[0].layer().customProperty('fiberweave/source_context'))
        finally:project.clear()

    @classmethod
    def setUpClass(cls):
        from qgis.core import QgsApplication
        from qgis.PyQt.QtGui import QFont, QFontDatabase
        cls.app = QgsApplication.instance() or QgsApplication([], False); cls.app.initQgis()
        for font in ('C:/Windows/Fonts/msyh.ttc', 'C:/Windows/Fonts/segoeui.ttf'):
            QFontDatabase.addApplicationFont(font)
        cls.app.setFont(QFont('Microsoft YaHei', 9))
        OUT.mkdir(parents=True, exist_ok=True)

    def setUp(self):
        from qgis.PyQt.QtWidgets import QWidget
        self.temp = tempfile.TemporaryDirectory(prefix='panel-', dir=OUT)
        self.root = Path(self.temp.name); self.wb = QWidget()
        self.panel = panel_module().MultisourceRoutingPanel(self.wb, registry_path=self.root / 'registry.json')

    def tearDown(self):
        if hasattr(self, 'panel'):
            self.panel.dispose(); self.panel.close(); self.panel.deleteLater()
        self.wb.close(); self.app.processEvents(); self.temp.cleanup()

    def manifest(self, folder='new', pid='NEW_ID', blocked=False):
        directory = self.root / folder; (directory / 'data').mkdir(parents=True)
        value = {'format': 'fiberweave.multisource-survey.v1', 'solver_kind': 'GENERIC', 'project_id': pid,
            'name': '通用工程 ' + folder, 'data_directory': '${SURVEY_ROOT}/data',
            'input_request': '${SURVEY_ROOT}/data/source-request.json',
            'config': {'surface_model': 'IMPORTED', 'generic_input': '${DATA_ROOT}/project-input.json',
                       'allow_shared_boundary_entry': False}}
        (directory / 'project.json').write_text(json.dumps(value), 'utf-8')
        (directory / 'import-result.json').write_text(json.dumps({'status': 'BLOCKED' if blocked else 'READY',
            'blocking_issues': ['MISSING_DEMAND'] if blocked else [], 'report_path': str(directory / '输入核验.html')}), 'utf-8')
        (directory / 'data/project-input.json').write_text(json.dumps({'blocking_issues': ['MISSING_DEMAND'] if blocked else []}), 'utf-8')
        return directory / 'project.json'

    def test_presets_default_and_generic_buttons_without_user_registry(self):
        self.assertEqual([self.panel.project_choice.itemData(i) for i in range(2)], ['Plan', 'EJA02'])
        self.assertEqual(self.panel.project_choice.count(), 2)
        self.assertEqual(self.panel.surface_model.currentData(), 'PRIMITIVES')
        self.assertTrue(self.panel.allow_shared_boundary_entry.isChecked())
        self.assertEqual(self.panel.new_project.text(), '新建项目')
        self.assertEqual(self.panel.configure_project.text(), '导入与配置')
        self.assertEqual(self.panel.open_project.text(), '打开项目')

    def test_custom_duplicate_logical_ids_have_unique_keys_and_restore_registry(self):
        from qgis.PyQt.QtWidgets import QWidget
        first = self.manifest('one', 'Plan'); second = self.manifest('two', 'Plan')
        self.panel.register_project(first); first_key = self.panel.project_choice.currentData()
        self.panel.register_project(second); second_key = self.panel.project_choice.currentData()
        self.assertNotEqual(first_key, second_key)
        self.assertNotEqual(first_key, 'Plan')
        self.assertEqual(self.panel.current_project_id(), 'Plan')
        self.assertEqual(Path(self.panel.current_manifest()), second)
        other_parent = QWidget(); other = panel_module().MultisourceRoutingPanel(other_parent, registry_path=self.root / 'registry.json')
        self.assertEqual(other.project_choice.count(), 4)
        self.assertEqual(other.project_choice.itemData(0), 'Plan')
        self.assertEqual(other.project_choice.itemData(1), 'EJA02')
        other.project_choice.setCurrentIndex(other.project_choice.findData(first_key))
        self.assertEqual(Path(other.current_manifest()), first)
        self.assertTrue(other.is_generic_project())
        other.dispose(); other.close(); other_parent.close()

    def test_generic_hides_preset_inputs_and_imported_proof_is_supported(self):
        self.panel.register_project(self.manifest())
        self.wb.show(); self.panel.show(); self.app.processEvents()
        self.assertEqual(self.panel.surface_model.currentData(), 'IMPORTED')
        self.assertFalse(self.panel.surface_model.isVisible())
        self.assertFalse(self.panel.primary_source.isVisible())
        self.assertFalse(self.panel.model_python.isVisible())
        self.assertFalse(self.panel.allow_shared_boundary_entry.isEnabled())
        prepared = self.root / 'prepared'; prepared.mkdir()
        (prepared / 'prepared-proof.json').write_text(json.dumps({'surface_model': 'IMPORTED'}), 'utf-8')
        self.assertEqual(self.panel.prepared_surface_model(prepared), 'IMPORTED')
        self.panel.project_choice.setCurrentIndex(0)
        self.assertEqual(self.panel.surface_model.currentData(), 'PRIMITIVES')
        self.assertTrue(self.panel.surface_model.isVisible())
        self.assertTrue(self.panel.primary_source.isVisible())
        self.panel.grab().save(str(OUT / 'integrated-presets.png'))

    def test_blocked_generic_is_registered_but_cannot_launch(self):
        from qgis.PyQt.QtWidgets import QMessageBox
        self.panel.register_project(self.manifest(blocked=True))
        self.assertFalse(self.panel.prepare.isEnabled())
        self.assertFalse(self.panel.solve.isEnabled())
        self.assertIn('MISSING_DEMAND', self.panel.detail.toPlainText())
        with patch.object(QMessageBox, 'warning') as warning:
            self.panel.run('PREPARE')
        self.assertIsNone(self.panel.process)
        self.assertTrue(warning.called)

    def test_standard_relative_manifest_resolves_config_under_data_directory(self):
        path = self.manifest(); data = json.loads(path.read_text('utf-8'))
        data['data_directory'] = 'data'; data['input_request'] = 'data/source-request.json'
        data['config']['generic_input'] = 'project-input.json'
        path.write_text(json.dumps(data), 'utf-8')
        self.panel.register_project(path)
        self.assertFalse(self.panel._generic_blocking_issues, self.panel._generic_blocking_issues)
        self.assertTrue(self.panel.prepare.isEnabled())

    def test_frozen_generic_source_restores_registered_identity_and_imported_mode(self):
        frozen = self.manifest('job/source-bundle', 'RESTORED')
        job = self.root / 'job'; prepared = job / 'prepared'; prepared.mkdir()
        (prepared / 'prepared-proof.json').write_text(json.dumps({'surface_model': 'IMPORTED', 'allow_shared_boundary_entry': False}), 'utf-8')
        self.panel.restore_source(job)
        self.assertEqual(self.panel.current_project_id(), 'RESTORED')
        self.assertEqual(Path(self.panel.current_manifest()), frozen)
        self.assertEqual(self.panel.surface_model.currentData(), 'IMPORTED')

    def test_generic_uses_existing_qprocess_protocol_and_logical_id_for_output(self):
        from qgis.PyQt.QtCore import QProcess
        from qgis.PyQt.QtWidgets import QMessageBox
        manifest = self.manifest(pid='PROCESS_ID'); self.panel.register_project(manifest)
        runtime = self.root / 'runtime'; worker = runtime / 'multisource_runtime/multisource_worker.py'
        worker.parent.mkdir(parents=True)
        worker.write_text("from pathlib import Path\nimport json,sys,time\nr=json.loads(Path(sys.argv[1]).read_text('utf8'));o=Path(r['output_directory']);(o/'observed-request.json').write_text(json.dumps(r),'utf8')\nwhile not (o/'cancel.request').exists():time.sleep(.02)\n", 'utf-8')
        self.panel.runtime = runtime; self.panel.outdir.setText(str(self.root / 'jobs'))
        resolver = SimpleNamespace(resolve_manifest=lambda path: json.loads(Path(path).read_text('utf-8')))
        # Core validation is separately exercised by importer/job tests. This
        # boundary tests the panel's real background-process request and cancel.
        with patch.dict(sys.modules, {'cad2gis': ModuleType('cad2gis'), 'cad2gis.design': ModuleType('cad2gis.design'),
                'cad2gis.design.multisource_routing_job': resolver}):
            with patch.object(QMessageBox, 'warning') as warning:
                self.panel.run('SOLVE')
                self.assertTrue(warning.called)
            self.assertIsNone(self.panel.output)
            self.panel.run('PREPARE')
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline and not (self.panel.output / 'observed-request.json').is_file():
            self.app.processEvents(); time.sleep(.01)
        observed = json.loads((self.panel.output / 'observed-request.json').read_text('utf-8'))
        self.assertEqual(observed['surface_model'], 'IMPORTED')
        self.assertNotIn('primary_provider', observed)
        self.assertNotIn('dependency_config', observed)
        self.assertTrue(self.panel.output.name.startswith('PROCESS_ID_'))
        self.assertNotIn('custom:', self.panel.output.name)
        self.assertFalse(self.panel.new_project.isEnabled())
        self.panel.cancel_job()
        while time.monotonic() < deadline and self.panel.process.state() != QProcess.NotRunning:
            self.app.processEvents(); time.sleep(.01)
        self.app.processEvents()
        self.assertEqual(self.panel.process.state(), QProcess.NotRunning)
        self.assertTrue(self.panel.new_project.isEnabled())
        self.assertFalse(self.panel.surface_model.isEnabled())
        self.assertFalse(self.panel.primary_source.isEnabled())

    def test_project_buttons_open_new_and_existing_generic_dialog(self):
        self.panel.register_project(self.manifest())
        calls = []
        class Dialog:
            created_project = None
            last_result = None
            def __init__(self, plugin_root, parent, existing_manifest=None):
                calls.append(existing_manifest)
            def exec_(self):
                return 0
        with patch.object(sys.modules['_generic_panel_smoke.generic_project'], 'GenericProjectDialog', Dialog):
            self.panel.new_project.click(); self.panel.configure_project.click()
        self.assertIsNone(calls[0])
        self.assertEqual(calls[1], self.panel.current_manifest())

    def test_generic_progress_and_terminal_completion_are_visible(self):
        self.panel.output=self.root/'progress-job';self.panel.output.mkdir()
        path=self.panel.output/'run-status.json'
        path.write_text(json.dumps(dict(status='RUNNING',progress=42)),'utf8')
        self.panel.refresh_state();self.assertEqual(self.panel.progress.value(),42)
        path.write_text(json.dumps(dict(status='COMPLETE',progress=100)),'utf8')
        self.panel.refresh_state();self.assertEqual(self.panel.progress.value(),100)

    def test_real_importer_creates_registers_and_reopens_project(self):
        from test_generic_project_import import payload
        plugin_root = Path(os.environ['APPDATA']) / 'QGIS/QGIS3/profiles/default/python/plugins/fiberweave'
        request = payload(self.root / 'actual-import', n=2, roots=2)
        dialog_class = sys.modules['_generic_panel_smoke.generic_project'].GenericProjectDialog
        dialog = dialog_class(plugin_root, existing_manifest=request)
        original_paths = list(sys.path)
        dialog.accept()
        self.assertEqual(sys.path, original_paths)
        self.assertIsNotNone(dialog.created_project, dialog.issues.toPlainText())
        self.assertEqual(dialog.created_project['status'], 'READY')
        self.panel.register_project(dialog.manifest_path)
        self.assertFalse(self.panel._generic_blocking_issues, self.panel.detail.toPlainText())
        self.assertEqual(self.panel.current_project_id(), 'Arbitrary_Campus_09')
        reopened = dialog_class(plugin_root, existing_manifest=dialog.manifest_path)
        restored = reopened.build_payload()
        self.assertEqual(len(restored['layers']['SITE']), 2)
        self.assertEqual(len(restored['layers']['IMB']), 2)
        self.assertEqual(restored['service_bindings'][1]['pm_code'], 'PM2')
        self.wb.resize(920, 900); self.panel.resize(900, 880); self.wb.show(); self.panel.show(); self.app.processEvents()
        self.panel.grab().save(str(OUT / 'integrated-generic-project.png'))
        dialog.close(); reopened.close()


if __name__ == '__main__':
    unittest.main(verbosity=2)
