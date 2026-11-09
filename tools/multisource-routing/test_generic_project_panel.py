"""Generic import extraction + native offscreen dialog contract.

Run with QGIS Python; never opens or modifies the user's QGIS project.
"""
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
HERE = Path(__file__).resolve().parent
OUT = Path(os.environ.get('GENERIC_UI_TEST_OUTPUT', str(Path(tempfile.gettempdir()) / 'generic-ui-tests')))


def module():
    name = 'generic_project_panel'
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, HERE / (name + '.py'))
        loaded = importlib.util.module_from_spec(spec)
        sys.modules[name] = loaded
        spec.loader.exec_module(loaded)
    return sys.modules[name]


def point(code, **props):
    return {'type': 'Feature', 'id': code, 'geometry': {'type': 'Point', 'coordinates': [100, 200]},
            'properties': {'CODE': code, **props}}


class ExtractionTests(unittest.TestCase):
    def test_import_preserves_raw_properties_relationships_and_source(self):
        raw = {'crs': 'EPSG:3857', 'layers': {'SITE': [point('PM1', TYPE='PM')],
                'BOITE': [point('P1', TYPE='PBO', REF_PM='PM1')],
                'IMB': [point('B1', BPE_CODE='P1', NB_LOGEMENT=7, odd_raw_alias='evidence')]},
               'field_evidence': [{'layer': 'IMB', 'code': 'B1', 'field': 'NB_LOGEMENT', 'source': 'CAD_LABEL'}],
               'relationships': {'premise_pbo': [{'premise_code': 'B1', 'pbo_code': 'P1',
                                                'is_entry': True, 'allocated_units': 7}]}}
        imported = module().load_design_records(raw, 'original.json')
        self.assertEqual(imported['layers']['IMB'][0]['properties']['odd_raw_alias'], 'evidence')
        self.assertEqual(imported['layers']['IMB'][0]['_source']['path'], 'original.json')
        self.assertEqual(imported['service_bindings'][0]['pm_code'], 'PM1')
        self.assertTrue(imported['service_bindings'][0]['is_entry'])
        self.assertEqual(imported['field_evidence'][0]['source'], 'CAD_LABEL')
        self.assertNotIn('_source', raw['layers']['IMB'][0])

    def test_no_distance_or_singleton_inference_for_missing_bindings(self):
        layers = {'SITE': [point('PM1')], 'BOITE': [point('P1', TYPE='PBO')],
                  'IMB': [point('B1', NB_LOGEMENT=5)]}
        self.assertEqual(module().explicit_service_bindings(layers), [])
        issues = module().payload_blockers({'name': 'missing', 'output_directory': str(OUT),
            'crs': 'EPSG:3857', 'layers': layers, 'surfaces': {'layers': {}},
            'service_bindings': [], 'settings': {}})
        self.assertTrue(any('B1' in item and '归属' in item for item in issues), issues)

    def test_partial_allocations_and_entry_remain_explicit(self):
        layers = {'BOITE': [point('P1', REF_PM='PM1')],
                  'IMB': [point('B1', BPE_CODE='P1', NB_LOGEMENT=7)]}
        rows = module().explicit_service_bindings(layers)
        self.assertEqual(rows[0]['pbo_code'], 'P1')
        self.assertEqual(rows[0]['pm_code'], 'PM1')
        self.assertNotIn('is_entry', rows[0])
        self.assertNotIn('allocated_units', rows[0])

    def test_official_demand_is_nb_loc_tot_and_source_alias_requires_mapping(self):
        payload = {'name': 'official', 'output_directory': str(OUT), 'crs': 'EPSG:3857',
            'layers': {'SITE': [point('PM1')], 'BOITE': [point('P1')],
                       'IMB': [point('B1', NB_LOC_TOT=7)]}, 'settings': {}}
        issues = module().payload_blockers(payload)
        self.assertFalse(any('需求' in item for item in issues), issues)
        payload['layers']['IMB'] = [point('B1', NB_LOGEMENT=7)]
        issues = module().payload_blockers(payload)
        self.assertTrue(any('NB_LOC_TOT' in item for item in issues), issues)
        self.assertIn('NB_LOC_TOT', module().FIELDS['IMB'])

    def test_group_ids_only_use_explicit_source_group(self):
        footprints = [{'properties': {'CODE': 'B1', 'GROUP_ID': 'G1'}},
                      {'properties': {'CODE': 'B2', 'GROUP_ID': 'G1'}},
                      {'properties': {'CODE': 'B3'}}]
        self.assertEqual(module().groups_from_footprints(footprints), [{'id': 'G1', 'buildings': ['B1', 'B2']}])

    def test_csv_does_not_turn_text_false_into_entry_true(self):
        rows = module().read_bindings_csv('imb_code,pbo_code,pm_code,is_entry,allocated_units\nB1,P1,PM1,false,4\nB1,P2,PM1,true,3\n')
        self.assertFalse(rows[0]['is_entry'])
        self.assertTrue(rows[1]['is_entry'])
        self.assertEqual(rows[1]['allocated_units'], 3)
        with self.assertRaises(ValueError):
            module().read_bindings_csv('imb_code,pbo_code,is_entry\nB1,P1,maybe\n')


class NativeQtTests(unittest.TestCase):
    def test_closed_service_regions_are_default_and_explicit_legacy_choice_roundtrips(self):
        dialog=module().GenericProjectDialog(HERE)
        self.assertEqual(dialog.build_payload()['settings']['service_zone_policy'],'CONTIGUOUS_CLOSED_REGION')
        dialog.close()
        raw={'crs':'EPSG:32748','layers':{},'settings':{'service_zone_policy':'OWNED_ASSET_FOOTPRINT'}}
        dialog=module().GenericProjectDialog(HERE,existing_manifest=raw)
        self.assertEqual(dialog.build_payload()['settings']['service_zone_policy'],'OWNED_ASSET_FOOTPRINT')
        dialog.close()

    def test_new_upstream_is_separate_opt_in_and_mapping_roundtrips(self):
        raw={'crs':'EPSG:32748','layers':{},'settings':{'plan_nro_upstream':True,
            'pm_nro_assignments':{'PM1':'NRO1'},'source_upstream_policy':'PRESERVE_PENDING_CONTEXT'}}
        dialog=module().GenericProjectDialog(HERE,existing_manifest=raw)
        self.assertTrue(dialog.plan_upstream.isChecked())
        self.assertEqual(dialog.build_payload()['settings']['pm_nro_assignments'],{'PM1':'NRO1'})
        dialog.plan_upstream.setChecked(False)
        self.assertFalse(dialog.build_payload()['settings']['plan_nro_upstream'])
        self.assertEqual(dialog.build_payload()['settings']['source_upstream_policy'],'PRESERVE_PENDING_CONTEXT')
        self.assertTrue(raw['settings']['plan_nro_upstream'])
        dialog.close()

    def test_upstream_policy_defaults_strict_and_requires_explicit_opt_in(self):
        dialog=module().GenericProjectDialog(HERE)
        self.assertEqual(dialog.source_upstream_policy.currentData(),'STRICT_VERIFIED')
        self.assertEqual(dialog.build_payload()['settings']['source_upstream_policy'],'STRICT_VERIFIED')
        index=dialog.source_upstream_policy.findData('PRESERVE_PENDING_CONTEXT')
        self.assertIn('既有上联仅作待核背景',dialog.source_upstream_policy.itemText(index))
        dialog.source_upstream_policy.setCurrentIndex(index)
        payload=dialog.build_payload()
        self.assertEqual(payload['settings']['source_upstream_policy'],'PRESERVE_PENDING_CONTEXT')
        path=OUT/'upstream-pending-draft.json';dialog.save_draft(path)
        reopened=module().GenericProjectDialog(HERE,existing_manifest=path)
        self.assertEqual(reopened.source_upstream_policy.currentData(),'PRESERVE_PENDING_CONTEXT')
        dialog.close();reopened.close()

    def test_pending_upstream_setting_roundtrip_does_not_mutate_original_source(self):
        raw={'crs':'EPSG:32748','layers':{},'settings':{'source_upstream_policy':'PRESERVE_PENDING_CONTEXT'}}
        before=json.loads(json.dumps(raw))
        dialog=module().GenericProjectDialog(HERE,existing_manifest=raw)
        self.assertEqual(dialog.source_upstream_policy.currentData(),'PRESERVE_PENDING_CONTEXT')
        self.assertEqual(dialog.build_payload()['settings']['source_upstream_policy'],'PRESERVE_PENDING_CONTEXT')
        self.assertEqual(raw,before)
        dialog.close()

    def test_upstream_policy_does_not_follow_missing_carrier_and_rejects_unknown_mode(self):
        raw={'crs':'EPSG:32748','layers':{'CABLE':[point('OBSERVED-UPSTREAM',TYPE_CABLE='TRANSPORT',CODE_INFRA=None)]},'settings':{}}
        dialog=module().GenericProjectDialog(HERE,existing_manifest=raw)
        self.assertEqual(dialog.source_upstream_policy.currentData(),'STRICT_VERIFIED')
        dialog.close()
        raw['settings']['source_upstream_policy']='HIDE_MISSING_SOURCE'
        dialog=module().GenericProjectDialog(HERE,existing_manifest=raw)
        self.assertIn('口径无效',dialog.issues.toPlainText())
        with self.assertRaises(ValueError):dialog.build_payload()
        dialog.close()

    def test_pm_reassignment_is_explicit_and_roundtrips_without_source_changes(self):
        raw={'crs':'EPSG:32748','layers':{},'settings':{'allow_pm_reassignment':True}}
        dialog=module().GenericProjectDialog(HERE,existing_manifest=raw)
        self.assertTrue(dialog.pm_reassignment.isChecked())
        self.assertTrue(dialog.build_payload()['settings']['allow_pm_reassignment'])
        dialog.pm_reassignment.setChecked(False)
        self.assertFalse(dialog.build_payload()['settings']['allow_pm_reassignment'])
        self.assertTrue(raw['settings']['allow_pm_reassignment'])
        dialog.close()

    @classmethod
    def setUpClass(cls):
        from qgis.core import QgsApplication
        cls.app = QgsApplication.instance() or QgsApplication([], False)
        cls.app.initQgis()
        from qgis.PyQt.QtGui import QFont, QFontDatabase
        for font in ('C:/Windows/Fonts/msyh.ttc', 'C:/Windows/Fonts/segoeui.ttf'):
            QFontDatabase.addApplicationFont(font)
        cls.app.setFont(QFont('Microsoft YaHei', 9))
        OUT.mkdir(parents=True, exist_ok=True)

    def test_group_roundtrip_keeps_gate_limit_openings_and_metadata(self):
        group = {'id': 'COURT', 'buildings': ['B1', 'B2'], 'maximum_entries': 1,
                 'unrestricted_openings': [{'type': 'LineString', 'coordinates': [[0, 1], [0, 2]]}],
                 'evidence': {'source': 'engineer-confirmed-gates'}}
        dialog = module().GenericProjectDialog(HERE, existing_manifest={
            'crs': 'EPSG:3857', 'layers': {}, 'groups': [group]})
        self.assertEqual(dialog.build_payload()['groups'], [group])
        dialog.groups_table.item(0, 0).setText('RENAMED')
        dialog.groups_table.item(0, 1).setText('B1,B3')
        dialog.groups_table.item(0, 2).setText('3')
        row = dialog.build_payload()['groups'][0]
        self.assertEqual(row, dict(group, id='RENAMED', buildings=['B1', 'B3'], maximum_entries=3))
        self.assertEqual(group['maximum_entries'], 1)
        saved = OUT / 'group-gates-roundtrip.json'; dialog.save_draft(saved)
        reopened = module().GenericProjectDialog(HERE, existing_manifest=saved)
        self.assertEqual(reopened.build_payload()['groups'], [row])
        dialog.close(); reopened.close()

    def test_group_count_scope_is_explicit_and_preserves_legacy_default(self):
        dialog=module().GenericProjectDialog(HERE)
        dialog._add_group({'id':'COURT','buildings':['B1','B2'],'maximum_entries':2})
        scope=dialog.groups_table.cellWidget(0,3)
        self.assertIsNotNone(scope)
        self.assertNotIn('entry_count_scope',dialog.build_payload()['groups'][0])
        scope.setCurrentIndex(scope.findData('SHARED_NONOPENING'))
        self.assertEqual(dialog.build_payload()['groups'][0]['entry_count_scope'],'SHARED_NONOPENING')
        saved=OUT/'opening-scope-draft.json';dialog.save_draft(saved)
        reopened=module().GenericProjectDialog(HERE,existing_manifest=saved)
        self.assertEqual(reopened.groups_table.cellWidget(0,3).currentData(),'SHARED_NONOPENING')
        dialog.close();reopened.close()

    def test_group_entry_limit_defaults_and_rejects_invalid_edits(self):
        dialog = module().GenericProjectDialog(HERE)
        dialog._add_group({'id': 'NEW', 'buildings': ['B1']})
        self.assertEqual(dialog.build_payload()['groups'][0]['maximum_entries'], 2)
        for value in ('0', '-1', '1.5', '', 'not-a-number'):
            with self.subTest(value=value):
                dialog.groups_table.item(0, 2).setText(value)
                with self.assertRaises(ValueError):
                    dialog.build_payload()
        dialog.close()

    def test_group_csv_reads_explicit_entry_limit(self):
        from qgis.PyQt.QtWidgets import QFileDialog
        path = OUT / 'groups-with-limit.csv'
        path.write_text('id,buildings,maximum_entries\nG1,B1;B2,1\nG2,B3,\n', 'utf-8')
        dialog = module().GenericProjectDialog(HERE)
        with patch.object(QFileDialog, 'getOpenFileName', return_value=(str(path), '')):
            dialog.choose_groups()
        self.assertEqual(dialog.build_payload()['groups'], [
            {'id': 'G1', 'buildings': ['B1', 'B2'], 'maximum_entries': 1},
            {'id': 'G2', 'buildings': ['B3'], 'maximum_entries': 2}])
        dialog.close()

    def test_real_import_dialog_normalizes_projected_xy_with_raw_evidence(self):
        # Import the workspace implementation before the dialog adds its frozen
        # runtime directory. This exercises real Qt and the actual importer.
        import generic_project_import
        from qgis.PyQt.QtWidgets import QDialog
        runtime = Path('C:/Users/ssss/AppData/Roaming/QGIS/QGIS3/profiles/default/python/plugins/fiberweave')
        def source(code, x, y, **values):
            return {'geometry': {'type': 'Point', 'coordinates': [x, y]},
                    'properties': dict(CODE=code, X=x, Y=y, **values)}
        def polygon(code, xmin, ymin, xmax, ymax):
            return {'geometry': {'type': 'Polygon', 'coordinates': [[[xmin, ymin], [xmax, ymin],
                [xmax, ymax], [xmin, ymax], [xmin, ymin]]]}, 'properties': {'CODE': code}}
        evidence = {'layer': 'SITE', 'code': 'PM1', 'field': 'COMMENT', 'value': 'Source cabinet',
                    'basis': 'SURVEY_FACT', 'source_refs': ['CAD_HANDLE:AB8']}
        request = {'name': 'Projected source', 'output_directory': str(OUT / 'projected-xy'),
            'crs': 'EPSG:32748', 'metric_crs': 'EPSG:32748',
            'layers': {'SITE': [source('PM1', 499990, 9200000, TYPE='PM', COMMENT='Source cabinet')],
                       'BOITE': [source('P1', 500021, 9200021, TYPE='PBO', MODE_POSE='IMMEUBLE')],
                       'IMB': [source('B1', 500024, 9200024, NB_LOC_TOT=5)]},
            'surfaces': {'crs': 'EPSG:32748', 'layers': {
                'buildings': [polygon('B1', 500020, 9200020, 500028, 9200028)],
                'design_scope': [polygon('S', 499980, 9199980, 500050, 9200050)]}},
            'service_bindings': [{'imb_code': 'B1', 'pbo_code': 'P1', 'pm_code': 'PM1', 'is_entry': True}],
            'field_evidence': [evidence],
            'settings': {'confirmed_inputs': True, 'no_roads_confirmed': True, 'allow_generated_indoor_plan': True}}
        dialog = module().GenericProjectDialog(runtime, existing_manifest=request)
        dialog.accept()
        self.assertEqual(dialog.result(), QDialog.Accepted, dialog.issues.toPlainText())
        imported = generic_project_import.read(dialog.created_project['input_path'])
        row = imported['original']['layers']['SITE'][0]
        self.assertEqual([row['properties']['X'], row['properties']['Y']], row['geometry']['coordinates'])
        self.assertLess(abs(row['properties']['Y']), 90)
        self.assertIn(evidence, imported['original']['field_evidence'])
        raw = generic_project_import.read(Path(dialog.created_project['input_path']).parent / 'source-request.json')
        self.assertEqual(raw['layers']['SITE'][0]['properties']['X'], 499990)
        dialog.close()

    def test_extract_transforms_crs_preserves_feature_id_and_raw_alias(self):
        from qgis.core import QgsVectorLayer, QgsFeature, QgsGeometry, QgsPointXY
        layer = QgsVectorLayer('Point?crs=EPSG:4326&field=house:string&field=units:integer', 'source', 'memory')
        feature = QgsFeature(layer.fields()); feature.setAttributes(['B11', 9])
        feature.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(1, 1)))
        layer.dataProvider().addFeatures([feature])
        rows = module().extract_qgis_layer(layer, 'IMB', {'CODE': 'house', 'NB_LOC_TOT': 'units'}, 'EPSG:3857')
        self.assertEqual(rows[0]['properties']['CODE'], 'B11')
        self.assertEqual(rows[0]['properties']['house'], 'B11')
        self.assertEqual(rows[0]['properties']['NB_LOC_TOT'], 9)
        self.assertEqual(rows[0]['_source']['crs'], 'EPSG:4326')
        self.assertEqual(rows[0]['_source']['feature_id'], 1)
        self.assertAlmostEqual(rows[0]['geometry']['coordinates'][0], 111319.4908, places=2)
        self.assertAlmostEqual(layer.getFeature(1).geometry().asPoint().x(), 1)

    def test_file_loader_maps_geojson_without_touching_current_map(self):
        from qgis.core import QgsProject
        from qgis.PyQt.QtWidgets import QFileDialog
        path = OUT / 'source-points.geojson'
        path.write_text(json.dumps({'type': 'FeatureCollection', 'features': [point('IMB_FILE', NB_LOC_TOT=12)]}), 'utf-8')
        before = set(QgsProject.instance().mapLayers())
        dialog = module().GenericProjectDialog(HERE)
        with patch.object(QFileDialog, 'getOpenFileNames', return_value=([str(path)], '')):
            dialog.choose_vector()
        sources = [layer for layer in dialog._sources.values() if str(path) in layer.source()]
        self.assertEqual(len(sources), 1, dialog.issues.toPlainText())
        combo = dialog.role_combos['IMB']; combo.setCurrentIndex(combo.findData(sources[0].id()))
        dialog.crs.setText('EPSG:4326')
        payload = dialog.build_payload()
        self.assertEqual(payload['layers']['IMB'][0]['properties']['CODE'], 'IMB_FILE')
        self.assertEqual(payload['layers']['IMB'][0]['properties']['NB_LOC_TOT'], 12)
        self.assertIn(str(path), payload['source_files'])
        self.assertEqual(set(QgsProject.instance().mapLayers()), before)
        dialog.close()

    def test_geopackage_sublayer_choice_loads_only_selected_layer(self):
        from qgis.core import QgsFeature, QgsGeometry, QgsPointXY, QgsProject, QgsVectorFileWriter, QgsVectorLayer
        from qgis.PyQt.QtWidgets import QFileDialog, QInputDialog
        path = OUT / 'two-layers.gpkg'
        for index, name in enumerate(('SOURCE_A', 'SOURCE_B')):
            layer = QgsVectorLayer('Point?crs=EPSG:3857&field=CODE:string', name, 'memory')
            feature = QgsFeature(layer.fields()); feature.setAttributes([name])
            feature.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(100, 200)))
            layer.dataProvider().addFeatures([feature])
            options = QgsVectorFileWriter.SaveVectorOptions(); options.driverName = 'GPKG'; options.layerName = name
            options.actionOnExistingFile = QgsVectorFileWriter.CreateOrOverwriteFile if index == 0 else QgsVectorFileWriter.CreateOrOverwriteLayer
            result = QgsVectorFileWriter.writeAsVectorFormatV3(layer, str(path), QgsProject.instance().transformContext(), options)
            self.assertEqual(result[0], QgsVectorFileWriter.NoError, result)
        dialog = module().GenericProjectDialog(HERE)
        def choose(parent, title, prompt, labels, *args):
            return next(label for label in labels if label.startswith('SOURCE_B')), True
        with patch.object(QFileDialog, 'getOpenFileNames', return_value=([str(path)], '')):
            with patch.object(QInputDialog, 'getItem', side_effect=choose):
                dialog.choose_vector()
        selected = [layer for layer in dialog._sources.values() if str(path) in layer.source()]
        self.assertEqual([layer.name() for layer in selected], ['SOURCE_B'], dialog.issues.toPlainText())
        self.assertEqual(next(selected[0].getFeatures())['CODE'], 'SOURCE_B')
        dialog.close()

    def test_dialog_restores_draft_and_keeps_all_controls_inside_small_window(self):
        from qgis.PyQt.QtWidgets import QScrollArea
        draft = {'name': '另一个项目', 'output_directory': str(OUT), 'crs': 'EPSG:3857',
                 'layers': {'SITE': [point('PM1')], 'IMB': [point('B1', NB_LOGEMENT=4)],
                            'BOITE': [point('P1', TYPE='PBO', REF_PM='PM1')]},
                 'surfaces': {'crs': 'EPSG:3857', 'layers': {}},
                 'service_bindings': [{'imb_code': 'B1', 'pbo_code': 'P1', 'pm_code': 'PM1', 'is_entry': True}],
                 'field_evidence': [{'code': 'B1', 'source_handle': 'AB8'}],
                 'settings': {'no_roads_confirmed': True}}
        dialog = module().GenericProjectDialog(HERE, existing_manifest=draft)
        dialog.resize(760, 580); dialog.show(); self.app.processEvents()
        self.assertEqual(dialog.name.text(), '另一个项目')
        self.assertTrue(dialog.findChildren(QScrollArea))
        payload = dialog.build_payload()
        self.assertEqual(payload['service_bindings'][0]['pbo_code'], 'P1')
        self.assertTrue(payload['settings']['no_roads_confirmed'])
        self.assertFalse(payload['settings']['accepted_research_assumptions'])
        self.assertEqual(payload['field_evidence'], [{'code': 'B1', 'source_handle': 'AB8'}])
        self.assertLessEqual(dialog.minimumSizeHint().width(), 760)
        self.assertLessEqual(dialog.minimumSizeHint().height(), 580)
        dialog.grab().save(str(OUT / 'generic-project-dialog.png'))
        saved = OUT / 'draft-roundtrip.json'; dialog.save_draft(saved)
        reopened = module().GenericProjectDialog(HERE, existing_manifest=saved)
        self.assertEqual(reopened.build_payload()['layers']['IMB'][0]['properties']['CODE'], 'B1')
        dialog.close(); reopened.close()

    def test_manual_relationship_edit_records_confirmation_and_original_reference(self):
        dialog = module().GenericProjectDialog(HERE, existing_manifest={'crs': 'EPSG:3857',
            'layers': {}, 'service_bindings': [{'imb_code': 'B1', 'pbo_code': 'P1',
            'pm_code': 'PM1', '_source': {'kind': 'EXPLICIT_IMB_BPE_CODE'}}]})
        dialog.bindings_table.item(0, 1).setText('P2')
        row = dialog.build_payload()['service_bindings'][0]
        self.assertEqual(row['_source']['kind'], 'EXPLICIT_UI_CONFIRMATION')
        self.assertEqual(row['_source']['original_binding']['pbo_code'], 'P1')
        self.assertEqual(row['_source']['original_binding']['_source']['kind'], 'EXPLICIT_IMB_BPE_CODE')
        dialog.close()

    def test_blocked_import_keeps_dialog_and_draft_manifest_open_then_success_accepts(self):
        from qgis.PyQt.QtWidgets import QDialog
        polygon = {'type': 'Feature', 'geometry': {'type': 'Polygon',
            'coordinates': [[[0, 0], [300, 0], [300, 300], [0, 300], [0, 0]]]}, 'properties': {'CODE': 'B1'}}
        request = {'name': '测试工程', 'output_directory': str(OUT), 'crs': 'EPSG:3857',
            'layers': {'SITE': [point('PM1')], 'BOITE': [point('P1', TYPE='PBO', REF_PM='PM1', CAPACITE=12)],
                'IMB': [point('B1', NB_LOC_TOT=4)]},
            'surfaces': {'crs': 'EPSG:3857', 'layers': {'buildings': [polygon], 'design_scope': [polygon]}},
            'service_bindings': [{'imb_code': 'B1', 'pbo_code': 'P1', 'pm_code': 'PM1', 'is_entry': True}],
            'settings': {'confirmed_inputs': True, 'no_roads_confirmed': True}}
        dialog = module().GenericProjectDialog(HERE, existing_manifest=request)
        # The importer is owned by a separate implementation task. Stub only its
        # return boundary; extraction, preflight, state changes and Qt are real.
        results = iter([{'status': 'BLOCKED', 'manifest_path': 'blocked/project.json',
            'report_path': 'blocked/issues.json', 'blocking_issues': ['未知地面待核']},
            {'status': 'READY', 'manifest_path': 'ready/project.json', 'blocking_issues': []}])
        calls = []
        def create(payload, runtime_root):
            calls.append((payload, runtime_root)); return next(results)
        with patch.dict(sys.modules, {'generic_project_import': SimpleNamespace(create_project=create)}):
            dialog.accept()
            self.assertIsNone(dialog.created_project)
            self.assertEqual(dialog.manifest_path, 'blocked/project.json')
            self.assertNotEqual(dialog.result(), QDialog.Accepted)
            self.assertIn('blocked/issues.json', dialog.issues.toPlainText())
            dialog.accept()
        self.assertEqual(dialog.result(), QDialog.Accepted)
        self.assertEqual(dialog.created_project['manifest_path'], 'ready/project.json')
        self.assertEqual(calls[0][1], HERE / 'engine/cold_runtime')
        self.assertEqual(calls[0][0]['layers']['IMB'][0]['properties']['NB_LOC_TOT'], 4)
        dialog.close()

    def test_restores_importer_manifest_data_root_request(self):
        base = OUT / 'manifest-reopen'; data = base / 'private-data'; data.mkdir(parents=True, exist_ok=True)
        (data / 'source-request.json').write_text(json.dumps({'name': '来自私有原始输入',
            'crs': 'EPSG:3857', 'layers': {'IMB': [point('B4', NB_LOC_TOT=6)]}}), 'utf-8')
        manifest = base / 'project.json'
        manifest.write_text(json.dumps({'project_id': 'SAFE', 'data_directory': '${SURVEY_ROOT}/private-data',
            'input_request': '${SURVEY_ROOT}/private-data/source-request.json'}), 'utf-8')
        dialog = module().GenericProjectDialog(HERE, existing_manifest=manifest)
        self.assertEqual(dialog.name.text(), '来自私有原始输入')
        self.assertEqual(dialog.build_payload()['layers']['IMB'][0]['properties']['NB_LOC_TOT'], 6)
        dialog.close()


if __name__ == '__main__':
    unittest.main(verbosity=2)
