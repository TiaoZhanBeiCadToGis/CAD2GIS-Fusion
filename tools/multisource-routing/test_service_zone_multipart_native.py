"""Polygon-family support only for ZPM/ZNRO, with real native I/O parity.

The geometry fixtures have no demand/network feasibility claim. All output and
portability copies are tiny generated files on C:, never source imagery/models.
"""
from copy import deepcopy
import hashlib
import importlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

from shapely.geometry import Point,Polygon,MultiPolygon,MultiPoint,LineString,MultiLineString,GeometryCollection,box,mapping,shape

HERE=Path(__file__).resolve().parent
RUNTIME=Path(os.environ['APPDATA'])/'QGIS/QGIS3/profiles/default/python/plugins/fiberweave/engine/cold_runtime'


def engine():
    if str(RUNTIME)not in sys.path:sys.path.insert(0,str(RUNTIME))
    import cad2gis.design
    override=str(HERE/'engine_overrides')
    if override not in cad2gis.design.__path__:cad2gis.design.__path__.insert(0,override)
    return importlib.import_module('cad2gis.design.eight_layer_output')


def fixture(zones=True):
    module=engine();schema=module.load_schema();layers={key:[]for key in module.LAYERS}
    def row(role,code,geom,**values):
        props=dict.fromkeys(schema[role]);props.update(CODE=code,**values)
        return dict(properties=props,geometry=mapping(geom))
    layers['SITE']=[row('SITE','PM1',Point(106,-6),TYPE='PM'),row('SITE','PM2',Point(106.002,-5.998),TYPE='PM')]
    if zones:
        shell=box(106,-6,106.0004,-5.9996)
        single=Polygon(shell.exterior.coords,[box(106.0001,-5.9999,106.0002,-5.9998).exterior.coords])
        second=Polygon(box(106.0007,-6,106.0012,-5.9996).exterior.coords,
            [box(106.0008,-5.9999,106.0009,-5.9998).exterior.coords])
        multi=MultiPolygon([second,box(106.0015,-5.9995,106.002,-5.999)])
        for role in ('ZPM','ZNRO'):
            layers[role]=[row(role,role+'-SINGLE',single),row(role,role+'-MULTI',multi)]
    return dict(crs='EPSG:4326',project_crs='EPSG:32748',schema=schema,layers=layers,
        relationships=dict(premise_pbo=[],cable_infrastructure=[]),
        association_expectations=dict(premise_pbo=[],cable_paths={}),source_totals=dict(premises=0,units=0),
        absence_reasons=dict.fromkeys(module.LAYERS,'SYNTHETIC_GEOMETRY_WRITER_FIXTURE'),
        fixture_basis='NATIVE_GEOMETRY_ONLY_NOT_SOLVER_FEASIBILITY')


class BusinessGeometryFamilyTests(unittest.TestCase):
    def test_mixed_polygon_and_multipolygon_pass_without_schema_change(self):
        value=fixture();before=deepcopy(value)
        self.assertEqual(engine().validate_package(value)['schema_and_references'],'PASS')
        self.assertEqual(sum(map(len,value['schema'].values())),141)
        self.assertEqual(value,before)

    def test_other_layer_types_null_scope_and_invalid_zones_stay_strict(self):
        for role,geometry in [('SITE',MultiPoint([(106,-6)])),('CABLE',MultiLineString([[(106,-6),(106.001,-6)]]))]:
            value=fixture(False)
            if role=='SITE':value['layers']['SITE'][0]['geometry']=mapping(geometry)
            else:
                props=dict.fromkeys(value['schema'][role]);props.update(CODE='BAD')
                value['layers'][role]=[dict(properties=props,geometry=mapping(geometry))]
            with self.assertRaisesRegex(ValueError,'DESIGN_GEOMETRY_TYPE'):
                engine().validate_package(value)
        for geometry in (None,mapping(GeometryCollection([box(0,0,1,1)])),
            mapping(MultiPolygon([box(0,0,2,2),box(1,1,3,3)])),mapping(Polygon([(0,0),(1,1),(0,1),(1,0),(0,0)]))):
            value=fixture();value['layers']['ZPM'][0]['geometry']=geometry
            with self.assertRaisesRegex(ValueError,'DESIGN_(NULL_GEOMETRY_SCOPE|GEOMETRY_TYPE)'):
                engine().validate_package(value)


class NativeMultipartTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ['QT_QPA_PLATFORM']='offscreen';os.environ['GDAL_PAM_ENABLED']='NO'
        engine()
        import scripts
        override=HERE/'script_overrides'
        if override.is_dir():scripts.__path__=[str(override),*list(scripts.__path__)]
        cls.writer=importlib.import_module('scripts.qgis_eight_layer_design')
        from qgis.core import QgsApplication
        existing=QgsApplication.instance()
        if existing is not None and not isinstance(existing,QgsApplication):
            raise unittest.SkipTest('Native writer tests require their dedicated QGIS process; QApplication is already owned by another UI fixture.')
        cls.root=Path(tempfile.mkdtemp(prefix='service-zone-multipart-native-'))
        if cls.root.drive.upper()!='C:':raise ValueError('NATIVE_TEST_OUTPUT_MUST_BE_C')
        cls.app=existing or QgsApplication([],False,str(cls.root/'isolated-profile'))
        if existing is None:cls.app.initQgis()

    @classmethod
    def tearDownClass(cls):
        from qgis.core import QgsProject
        QgsProject.instance().clear();cls.app.processEvents()

    def test_zone_memory_uses_multipart_storage_including_empty_layers(self):
        from qgis.core import QgsWkbTypes
        for empty in (False,True):
            value=fixture(not empty)
            for role in ('ZPM','ZNRO'):
                layer=self.writer.make_memory(value,role)
                self.assertEqual(QgsWkbTypes.flatType(layer.wkbType()),QgsWkbTypes.MultiPolygon)
                self.writer.validate_layer(layer,value,role)

    def test_empty_single_and_tiny_polygon_parts_survive_actual_file_roundtrips(self):
        from qgis.core import QgsProject,QgsVectorLayer,QgsWkbTypes
        base=box(106,-6,106.001,-5.999)
        tiny=box(106.002,-6,106.0020000001,-5.9999999999)
        hole=box(106.0002,-5.9998,106.0002000001,-5.9997999999)
        geometries=(None,base,MultiPolygon([Polygon(base.exterior.coords,[hole.exterior.coords]),tiny]))
        project=QgsProject()
        for index,geometry in enumerate(geometries):
            value=fixture();value['layers']['ZPM']=value['layers']['ZPM'][:1]if geometry is not None else[]
            if geometry is not None:value['layers']['ZPM'][0]['geometry']=mapping(geometry)
            for driver,suffix,short in (('GPKG','.gpkg',False),('ESRI Shapefile','.shp',True)):
                target=self.root/('roundtrip-'+str(index)+suffix)
                memory=self.writer.make_memory(value,'ZPM',short=short)
                self.writer.save(memory,target,driver,'ZPM',project)
                uri=str(target)+('|layername=ZPM'if driver=='GPKG'else'')
                reopened=QgsVectorLayer(uri,'ZPM','ogr')
                self.writer.validate_layer(reopened,value,'ZPM',short=short)
                if driver=='GPKG':self.assertEqual(QgsWkbTypes.flatType(reopened.wkbType()),QgsWkbTypes.MultiPolygon)

    def test_lost_tiny_island_or_hole_cannot_be_hidden_by_grid_snapping(self):
        base=box(106,-6,106.001,-5.999)
        tiny=box(106.002,-6,106.0020000001,-5.9999999999)
        hole=box(106.0002,-5.9998,106.0002000001,-5.9997999999)
        for expected in (MultiPolygon([base,tiny]),Polygon(base.exterior.coords,[hole.exterior.coords])):
            value=fixture();value['layers']['ZPM']=value['layers']['ZPM'][:1]
            value['layers']['ZPM'][0]['geometry']=mapping(expected)
            corrupted=deepcopy(value);corrupted['layers']['ZPM'][0]['geometry']=mapping(base)
            layer=self.writer.make_memory(corrupted,'ZPM')
            with self.assertRaisesRegex(ValueError,'EIGHT_LAYER_GEOMETRY_PARITY'):
                self.writer.validate_layer(layer,value,'ZPM')

    def test_invalid_native_overlap_is_not_accepted_as_topologically_equal_area(self):
        from qgis.core import QgsGeometry
        from osgeo import ogr
        value=fixture();value['layers']['ZPM']=value['layers']['ZPM'][:1]
        base=box(106,-6,106.001,-5.999);value['layers']['ZPM'][0]['geometry']=mapping(base)
        layer=self.writer.make_memory(value,'ZPM')
        duplicate=ogr.CreateGeometryFromJson(json.dumps(mapping(MultiPolygon([base,base]))))
        geometry=QgsGeometry();geometry.fromWkb(bytes(duplicate.ExportToWkb()))
        layer.dataProvider().changeGeometryValues({next(layer.getFeatures()).id():geometry})
        with self.assertRaisesRegex(ValueError,'EIGHT_LAYER_GEOMETRY'):
            self.writer.validate_layer(layer,value,'ZPM')

    def test_real_mixed_gpkg_shapefile_reopen_move_preserves_all_parts_holes_and_fields(self):
        from qgis.core import QgsProject,QgsVectorLayer
        value=fixture();before=deepcopy(value)
        source=self.root/'mixed-package.json';source.write_text(json.dumps(value),'utf8')
        source_sha=hashlib.sha256(source.read_bytes()).hexdigest()
        report=self.writer._build(source,self.root/'mixed-export')
        self.assertTrue(report['reopened_geometry_parity'])
        self.assertTrue(report['moved_geometry_parity'])
        self.assertTrue(report['moved_shape_geometry_parity'])
        moved=self.root/'independent-moved';shutil.copytree(self.root/'mixed-export',moved)
        project=QgsProject()
        try:
            self.assertTrue(project.read(str(moved/'PLAN_标准八层设计草案.qgz')))
            self.assertTrue(all(layer.isValid()for layer in project.mapLayers().values()))
            for name in self.writer.ORDER:
                layer=next(layer for layer in project.mapLayers().values()if layer.name()==name)
                self.writer.validate_layer(layer,value,name)
                portable=QgsVectorLayer(str(moved/'Shape'/(name+'.shp')),name,'ogr')
                self.writer.validate_layer(portable,value,name,short=True)
                if name in ('ZPM','ZNRO'):
                    for row in value['layers'][name]:
                        actual=next(feature for feature in layer.getFeatures()if feature['CODE']==row['properties']['CODE'])
                        found=shape(json.loads(actual.geometry().asJson(17)));expected=shape(row['geometry'])
                        self.assertTrue(found.equals(expected))
                        pieces=list(found.geoms)if found.geom_type=='MultiPolygon'else[found]
                        wanted=list(expected.geoms)if expected.geom_type=='MultiPolygon'else[expected]
                        self.assertEqual(len(pieces),len(wanted))
                        self.assertEqual(sum(len(p.interiors)for p in pieces),sum(len(p.interiors)for p in wanted))
        finally:project.clear()
        self.assertEqual(value,before)
        self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(),source_sha)


if __name__=='__main__':unittest.main(verbosity=2)
