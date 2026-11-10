"""Isolated native vector export checks; no UI window or screenshot."""
from copy import deepcopy
import importlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
import gc

os.environ['QT_QPA_PLATFORM']='offscreen'
HERE=Path(__file__).resolve().parent
ENGINE=Path(os.environ['APPDATA'])/'QGIS/QGIS3/profiles/default/python/plugins/fiberweave/engine'
sys.path[:0]=[str(HERE),str(ENGINE/'cold_runtime'),str(ENGINE/'vendor')]


class NativeSourceContextTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import scripts.build_qgis_project
        import cad2gis.design
        cad2gis.design.__path__.insert(0,str(HERE/'engine_overrides'))
        from qgis.core import QgsApplication
        cls.app=QgsApplication.instance()or QgsApplication([],False);cls.app.initQgis()
        cls.export=importlib.import_module('generic_native_export')
        cls.context=importlib.import_module('generic_source_context')
        cls.temps=[]

    @classmethod
    def tearDownClass(cls):
        from qgis.core import QgsProject
        QgsProject.instance().clear();cls.app.processEvents();gc.collect();cls.app.exitQgis()
        for temp in cls.temps:temp.cleanup()

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='generic-upstream-native-')
        self.root=Path(self.temp.name);(self.root/'fixed-inputs').mkdir()
        def point(code,x,**values):return dict(properties=dict(CODE=code,**values),geometry=dict(type='Point',coordinates=[x,9000010]))
        self.original=dict(crs='EPSG:32748',metric_crs='EPSG:32748',layers={key:[]for key in self.context.LAYERS})
        self.original['layers']['SITE']=[point('NRO-OBSERVED',500000,TYPE='NRO'),point('PM-OBSERVED',500010,TYPE='PM')]
        self.original['layers']['CABLE']=[dict(properties=dict(CODE='UPSTREAM',TYPE_CABLE='TRANSPORT',
            ORIGINE='NRO-OBSERVED',EXTREMITE='PM-OBSERVED',CODE_INFRA=None,LONGUEUR=999.0,RAW_ZERO=0,RAW_FALSE=False,RAW_NULL=None),
            geometry=dict(type='LineString',coordinates=[[500000,9000010],[500010,9000010]]))]
        self.context_data=self.context.build_source_context(self.original,'EPSG:32748','PRESERVE_PENDING_CONTEXT')
        self.path=self.root/'fixed-inputs/source-upstream-context.json'
        self.path.write_text(json.dumps(self.context_data,ensure_ascii=False,indent=3),'utf8')
        (self.root/'fixed-inputs/original-records.json').write_text(json.dumps(self.original,ensure_ascii=False,indent=3),'utf8')

    def tearDown(self):self.temps.append(self.temp)

    def test_policy_is_explicit_and_pending_requires_current_artifact(self):
        load=self.export._load_source_upstream_context
        with self.assertRaisesRegex(ValueError,'POLICY|CONFLICT'):
            load({},self.root,self.root/'fixed-inputs',self.original)
        loaded=load({'source_upstream_policy':'PRESERVE_PENDING_CONTEXT'},self.root,self.root/'fixed-inputs',self.original)
        self.assertEqual(loaded['context'],self.context_data)
        self.path.unlink()
        with self.assertRaisesRegex(ValueError,'REQUIRED'):
            load({'source_upstream_policy':'PRESERVE_PENDING_CONTEXT'},self.root,self.root/'fixed-inputs',self.original)
        self.assertIsNone(load({},self.root,self.root/'fixed-inputs',self.original))

    def test_pending_policy_without_observed_upstream_assets_needs_no_context_file(self):
        original=deepcopy(self.original);original['layers']['CABLE']=[]
        self.path.unlink()
        loaded=self.export._load_source_upstream_context({'source_upstream_policy':'PRESERVE_PENDING_CONTEXT'},
            self.root,self.root/'fixed-inputs',original)
        self.assertIsNone(loaded)
        self.assertFalse((self.root/'evidence/source-upstream-context').exists())
        self.export._dump(self.root/'fixed-inputs/original-records.json',original)
        scope=dict(type='Polygon',coordinates=[[[499990,9000000],[500040,9000000],[500040,9000040],[499990,9000040],[499990,9000000]]])
        self.export._dump(self.root/'prepared/design-surfaces.json',dict(crs='EPSG:32748',layers=dict(buildings=[],roads=[],
            design_scope=[dict(geometry=scope)],routing_surface_candidates=[dict(geometry=scope)],obstacles_static=[],unknown_ground=[])))
        proof=self.export.export_generic(dict(project_id='NO-UPSTREAM',metric_crs='EPSG:32748',output_directory=str(self.root),
            source_upstream_policy='PRESERVE_PENDING_CONTEXT'),require_results=False)
        self.assertTrue(proof['native_export_verified'])
        summary=json.loads((self.root/'multisource-result.json').read_text('utf8'))
        self.assertEqual(summary['estimate_scope'],'FULL_NETWORK_STRICT')
        self.assertEqual(summary['source_upstream_context_status'],'NO_SOURCE_UPSTREAM_ASSETS')
        self.assertIsNone(summary['source_upstream_context'])
        self.assertFalse((self.root/'evidence/source-upstream-context').exists())

    def test_background_raw_bytes_fields_and_geometry_remain_exact(self):
        from qgis.core import QgsProject
        source_bytes=self.path.read_bytes();before=deepcopy(self.original)
        loaded=self.export._load_source_upstream_context({'source_upstream_policy':'PRESERVE_PENDING_CONTEXT'},self.root,self.root/'fixed-inputs',self.original)
        project=QgsProject()
        try:
            evidence=self.export._append_source_upstream_context(project,self.root,loaded)
            self.assertEqual((self.root/evidence['raw_artifact']).read_bytes(),source_bytes)
            self.assertEqual((self.root/evidence['original_records_asset']).read_bytes(),(self.root/'fixed-inputs/original-records.json').read_bytes())
            cable_path=self.root/evidence['geojson_assets']['CABLE']
            feature=json.loads(cable_path.read_text('utf8'))['features'][0]
            self.assertEqual(feature['geometry'],self.original['layers']['CABLE'][0]['geometry'])
            self.assertEqual(feature['properties'],self.original['layers']['CABLE'][0]['properties'])
            self.assertEqual(self.original,before)
            self.assertTrue(project.layerTreeRoot().children()[0].itemVisibilityChecked())
            self.assertTrue(all(layer.name()not in self.context.LAYERS for layer in project.mapLayers().values()))
            self.assertTrue(all(layer.isValid()for layer in project.mapLayers().values()))
            cable=next(layer for layer in project.mapLayers().values()if 'CABLE'in layer.name())
            self.assertEqual(cable.crs().authid(),'EPSG:32748')
            self.assertEqual(cable.featureCount(),1)
            self.assertTrue(cable.customProperty('fiberweave/excluded_from_design_estimate'))
            self.assertFalse(cable.customProperty('fiberweave/upstream_connectivity_verified'))
            self.assertTrue(cable.customProperty('fiberweave/source_context'))
            self.assertTrue(cable.customProperty('fiberweave/reference_only'))
            self.assertTrue(cable.customProperty('fiberweave/not_design'))
        finally:project.clear()

    def test_pending_candidate_requires_excluded_ids_and_matching_account_scope(self):
        loaded=self.export._load_source_upstream_context({'source_upstream_policy':'PRESERVE_PENDING_CONTEXT'},self.root,self.root/'fixed-inputs',self.original)
        metadata=self.context.source_context_metadata(self.context_data)
        package=dict(layers={key:[]for key in self.context.LAYERS},source_upstream_context=deepcopy(metadata))
        account=dict(total_cost=1234,currency='MAD',estimate_scope=metadata['design_scope'],source_upstream_context=deepcopy(metadata))
        self.export._validate_source_context_candidate(package,account,loaded)
        package['layers']['CABLE']=deepcopy(self.original['layers']['CABLE'])
        with self.assertRaisesRegex(ValueError,'LEAK|EXCLUDED'):
            self.export._validate_source_context_candidate(package,account,loaded)
        package['layers']['CABLE']=[];account['estimate_scope']='FULL_NETWORK_STRICT'
        with self.assertRaisesRegex(ValueError,'SCOPE'):
            self.export._validate_source_context_candidate(package,account,loaded)

    def test_planned_upstream_scope_requires_real_bundle_and_current_contract_hash(self):
        from test_generic_upstream_package import baseline,route
        from generic_upstream_package import build_upstream_package
        from generic_upstream_contract import PLANNED_SCOPE
        from generic_project_import import DEFAULT_PRICES
        from generic_source_context import context_sha256
        module=lambda name:importlib.import_module('cad2gis.design.'+name)
        module('design_metric_context').set_metric_crs('EPSG:32748')
        package,profile=baseline(module)
        package,_=build_upstream_package(package,route(),DEFAULT_PRICES,profile=profile,engine=module)
        account=dict(estimate_scope=PLANNED_SCOPE,planned_upstream_contract_sha256=context_sha256(package['planned_upstream_contract']))
        self.export._validate_source_context_candidate(package,account,None)
        account['planned_upstream_contract_sha256']='0'*64
        with self.assertRaisesRegex(ValueError,'CONTRACT_CHANGED'):
            self.export._validate_source_context_candidate(package,account,None)
        account['planned_upstream_contract_sha256']=context_sha256(package['planned_upstream_contract'])
        account['estimate_scope']='FULL_NETWORK_STRICT'
        with self.assertRaisesRegex(ValueError,'SCOPE'):
            self.export._validate_source_context_candidate(package,account,None)

    def test_complete_native_export_keeps_context_outside_eight_layer_business_and_binds_raw_assets(self):
        from qgis.core import QgsProject
        from shapely.geometry import box,Point,LineString,mapping
        from cad2gis.design.eight_layer_output import load_schema
        from cad2gis.design.multisource_routing_job import verify_native_export
        original=deepcopy(self.original)
        original['layers']['IMB']=[dict(properties=dict(CODE='B1',NB_LOC_TOT=4),geometry=mapping(Point(500021,9000020)))]
        original['layers']['BOITE']=[dict(properties=dict(CODE='PBO1',TYPE='PBO',REF_PM='PM-OBSERVED'),geometry=mapping(Point(500022,9000020)))]
        context=self.context.build_source_context(original,'EPSG:32748','PRESERVE_PENDING_CONTEXT',active_pbo_codes=['PBO1'])
        self.export._dump(self.root/'fixed-inputs/original-records.json',original)
        self.export._dump(self.path,context)
        scope=box(499995,9000000,500040,9000040)
        self.export._dump(self.root/'prepared/design-surfaces.json',dict(crs='EPSG:32748',layers=dict(
            buildings=[dict(properties=dict(CODE='B1'),geometry=mapping(box(500018,9000017,500025,9000024)))],
            roads=[],unknown_ground=[],obstacles_static=[],design_scope=[dict(geometry=mapping(scope))],
            routing_surface_candidates=[dict(geometry=mapping(scope))])))
        schema=load_schema();layers={key:[]for key in schema}
        def canonical(role,code,geometry,**props):
            values=dict.fromkeys(schema[role]);values.update(CODE=code,**props)
            return dict(properties=values,geometry=geometry)
        for role in ('SITE','IMB','BOITE'):
            for row in original['layers'][role]:
                props=deepcopy(row['properties']);code=props.pop('CODE')
                layers[role].append(canonical(role,code,deepcopy(row['geometry']),**props))
        layers['BOITE'][0]['properties'].update(CODE_PTC='PT-END',CAPACITE=12)
        layers['PTECH']=[canonical('PTECH','PT-START',mapping(Point(500010,9000010)),TYPE='CHAMBRE'),
            canonical('PTECH','PT-END',mapping(Point(500022,9000020)),TYPE='IMMEUBLE')]
        line=LineString([(500010,9000010),(500022,9000020)])
        layers['CABLE']=[canonical('CABLE','DESIGN-DOWNSTREAM',mapping(line),ORIGINE='PM-OBSERVED',EXTREMITE='PBO1',
            CODE_INFRA='DESIGN-CARRIER',REF_PM='PM-OBSERVED',LONGUEUR=line.length,CAPACITE=12,TYPE_CABLE='DISTRIBUTION',MODE_POSE='SOUTERRAIN')]
        layers['INFRASTRUCTURE']=[canonical('INFRASTRUCTURE','DESIGN-CARRIER',mapping(line),ORIGINE='PT-START',EXTREMITE='PT-END',TYPE='SOUTERRAIN',LONGUEUR=line.length)]
        layers['ZPM']=[canonical('ZPM','PM-OBSERVED',mapping(scope),REF_SRO='PM-OBSERVED',NB_PRISES=4)]
        metadata=self.context.source_context_metadata(context)
        package=dict(crs='EPSG:32748',schema=schema,layers=layers,source_upstream_context=metadata,
            fixture_basis='SYNTHETIC_NATIVE_EXPORT_ONLY_NOT_SOLVER_FEASIBILITY')
        for mode,cost in [('COST',1000),('LENGTH',1100)]:
            self.export._dump(self.root/'solve/delivery'/mode/'design-records.json',package)
            self.export._dump(self.root/'solve/delivery'/mode/'accounting.json',dict(total_cost=cost,currency='MAD',
                estimate_scope=metadata['design_scope'],source_upstream_context=metadata,
                accounting_basis='SYNTHETIC_WRITER_FIXTURE_NOT_ENGINE_QUOTE'))
        original_bytes=(self.root/'fixed-inputs/original-records.json').read_bytes()
        proof=self.export.export_generic(dict(project_id='SOURCE-CONTEXT-TEST',project_name='Source context native fixture',
            metric_crs='EPSG:32748',output_directory=str(self.root),currency='MAD',
            source_upstream_policy='PRESERVE_PENDING_CONTEXT'))
        self.assertTrue(proof['native_export_verified'])
        self.assertTrue(proof['source_upstream_context']['design_estimate_checked'])
        summary=json.loads((self.root/'multisource-result.json').read_text('utf8'))
        self.assertEqual(summary['estimate_scope'],'PM_TO_IMB_WITH_SOURCE_UPSTREAM_PENDING')
        self.assertEqual(summary['source_upstream_context_sha256'],metadata['context_sha256'])
        self.assertEqual([summary['candidates'][mode]['total_cost']for mode in ('COST','LENGTH')],[1000,1100])
        for mode in ('COST','LENGTH'):
            project=QgsProject()
            try:
                self.assertTrue(project.read(str(self.root/f'候选_{mode}.qgz')))
                business=[layer for layer in project.mapLayers().values()if layer.name()in schema]
                self.assertEqual(len(business),8)
                self.assertEqual(sum(len(layer.fields())-int('fid'in layer.fields().names())for layer in business),141)
                cable=next(layer for layer in business if layer.name()=='CABLE')
                self.assertEqual([f['CODE']for f in cable.getFeatures()],['DESIGN-DOWNSTREAM'])
                background=next(layer for layer in project.mapLayers().values()if layer.name().startswith('SOURCE_UPSTREAM_CABLE'))
                self.assertEqual([f['CODE']for f in background.getFeatures()],['UPSTREAM'])
            finally:project.clear()
        self.assertEqual((self.root/'fixed-inputs/original-records.json').read_bytes(),original_bytes)
        raw=self.root/proof['source_upstream_context']['raw_artifact'];raw.write_bytes(raw.read_bytes()+b'\n')
        with self.assertRaisesRegex(ValueError,'MISSING_OR_CHANGED'):
            verify_native_export(self.root,require_results=True)


if __name__=='__main__':unittest.main(verbosity=2)
