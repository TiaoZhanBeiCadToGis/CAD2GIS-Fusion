"""Native regression for lossy display exports and source-derived identities.

Run with QGIS Python; every mutation is confined to the supplied scratch root.
"""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

from qgis.PyQt.QtCore import QVariant
from qgis.core import (QgsApplication, QgsCoordinateReferenceSystem, QgsFeature,
    QgsField, QgsGeometry, QgsProject, QgsVectorFileWriter, QgsVectorLayer)

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from qgis_plugin.cad2gis_design.workbench.delivery import read_delivery, _equivalent
from qgis_plugin.cad2gis_design.workbench.editing import (
    EditSession, create_working_copy, read_working_delivery, working_layers)

ROLES = ('SITE', 'BOITE', 'PTECH', 'IMB', 'CABLE', 'INFRASTRUCTURE', 'ZPM', 'ZNRO')


def write_layer(layer, path, role, project, driver):
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName, options.layerName, options.fileEncoding = driver, role, 'UTF-8'
    if driver == 'GPKG' and path.exists():
        options.actionOnExistingFile = QgsVectorFileWriter.CreateOrOverwriteLayer
    result = QgsVectorFileWriter.writeAsVectorFormatV3(layer, str(path), project.transformContext(), options)
    assert result[0] == QgsVectorFileWriter.NoError, result


def fixture(root, *, blank=False, ambiguous=False, unicode=False, blank_value=None):
    (root / 'gpkg').mkdir(parents=True)
    (root / 'Shape').mkdir()
    project = QgsProject.instance()
    gpkg = root / 'gpkg/source.gpkg'
    comment = ('甲' * 84 + 'ok source evidence') if unicode else ('x' * 253 + ' source evidence')
    counts = {}
    for role in ROLES:
        geometry = 'LineString' if role in ('CABLE', 'INFRASTRUCTURE') else 'Polygon' if role in ('ZPM', 'ZNRO') else 'Point'
        memory = QgsVectorLayer(geometry+'?crs=EPSG:4326', role, 'memory')
        memory.dataProvider().addAttributes([QgsField('CODE', QVariant.String, len=64),
            QgsField('HANDLE', QVariant.String, len=64), QgsField('COMMENT', QVariant.String, len=512)])
        memory.updateFields()
        source_rows = [('SITE-1','SITE-A','root','POINT (122 1)')] if role == 'SITE' else []
        if role == 'IMB':
            source_rows = [(blank_value if blank else 'IMB-1','HOME-A',comment,'POINT (122.001 1)'),
                           (blank_value if blank else 'IMB-2','HOME-B',comment,'POINT (122.001 1)' if ambiguous else 'POINT (122.002 1)')]
        for code, handle, text, wkt in source_rows:
            feature = QgsFeature(memory.fields())
            feature.setAttributes([code, handle, text])
            feature.setGeometry(QgsGeometry.fromWkt(wkt))
            assert memory.dataProvider().addFeatures([feature])[0]
        counts[role] = memory.featureCount()
        write_layer(memory, gpkg, role, project, 'GPKG')
        display = QgsVectorLayer(geometry+'?crs=EPSG:4326', role, 'memory')
        display.dataProvider().addAttributes([QgsField('CODE', QVariant.String, len=64),
                                             QgsField('COMMENT', QVariant.String, len=512)])
        display.updateFields()
        for code, handle, text, wkt in source_rows:
            feature = QgsFeature(display.fields())
            feature.setAttributes([code,text])
            feature.setGeometry(QgsGeometry.fromWkt(wkt))
            assert display.dataProvider().addFeatures([feature])[0]
        write_layer(display, root/'Shape'/f'{role}.shp', role, project, 'ESRI Shapefile')
    (root/'source_report.json').write_text('{"findings": []}', encoding='utf-8')
    manifest = {'contract_version':'1.0','source':{'name':'source.dwg','sha256':'a'*64},
        'crs':{'target_epsg':4326},'layer_counts':counts,
        'artifacts':{'geopackage':'gpkg/source.gpkg','audit_report_json':'source_report.json'}}
    (root/'conversion_manifest.json').write_text(json.dumps(manifest),encoding='utf-8')
    return comment


def load(root, shape=True):
    project = QgsProject.instance()
    project.clear()
    project.setCrs(QgsCoordinateReferenceSystem('EPSG:4326'))
    for role in ROLES:
        path = str(root/'Shape'/f'{role}.shp') if shape else str(root/'gpkg/source.gpkg')+'|layername='+role
        project.addMapLayer(QgsVectorLayer(path,role,'ogr'))
    return project


class DeliveryIdentityChecks(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix='identity-', dir=SCRATCH))

    def tearDown(self):
        QgsProject.instance().clear()

    def test_dbf_limit_preserves_full_canonical_evidence(self):
        comment = fixture(self.root)
        delivery = read_delivery(load(self.root))
        self.assertEqual(len(delivery['records']), 3)
        self.assertEqual({r['fields']['COMMENT'] for r in delivery['records'].values() if r['role']=='IMB'}, {comment})

    def test_utf8_dbf_truncation_only_at_complete_character(self):
        comment = fixture(self.root, unicode=True)
        delivery = read_delivery(load(self.root))
        self.assertEqual({r['fields']['COMMENT'] for r in delivery['records'].values() if r['role']=='IMB'}, {comment})

    def test_empty_business_codes_keep_distinct_source_identity(self):
        fixture(self.root, blank=True)
        canonical = read_delivery(load(self.root, False))
        display = read_delivery(load(self.root))
        self.assertEqual(set(canonical['records']),set(display['records']))
        records = [r for r in display['records'].values() if r['role']=='IMB']
        self.assertEqual({r['handle'] for r in records},{'HOME-A','HOME-B'})
        self.assertTrue(all(r['fields']['CODE'] is None for r in records))
        self.assertEqual(len({r['object_id'] for r in records}),2)

    def test_short_prefix_edit_is_not_mistaken_for_export_truncation(self):
        fixture(self.root)
        project = load(self.root)
        layer = next(l for l in project.mapLayers().values() if l.name()=='IMB')
        feature = next(layer.getFeatures())
        layer.startEditing()
        layer.changeAttributeValue(feature.id(),layer.fields().indexFromName('COMMENT'),'x'*252)
        self.assertTrue(layer.commitChanges())
        with self.assertRaises(ValueError):
            read_delivery(project)

    def test_ambiguous_empty_code_geometry_is_rejected(self):
        fixture(self.root, blank=True, ambiguous=True)
        with self.assertRaises(ValueError):
            read_delivery(load(self.root))

    def test_duplicate_source_handle_is_rejected(self):
        fixture(self.root)
        project = load(self.root, False)
        layer = next(l for l in project.mapLayers().values() if l.name() == 'IMB')
        features = list(layer.getFeatures())
        layer.startEditing()
        layer.changeAttributeValue(features[1].id(), layer.fields().indexFromName('HANDLE'), 'HOME-A')
        self.assertTrue(layer.commitChanges())
        with self.assertRaisesRegex(ValueError, 'HANDLE'):
            read_delivery(project)

    def test_duplicate_known_source_code_is_rejected(self):
        fixture(self.root)
        project = load(self.root, False)
        layer = next(l for l in project.mapLayers().values() if l.name() == 'IMB')
        features = list(layer.getFeatures())
        layer.startEditing()
        layer.changeAttributeValue(features[1].id(), layer.fields().indexFromName('CODE'), 'IMB-1')
        self.assertTrue(layer.commitChanges())
        with self.assertRaisesRegex(ValueError, 'CODE'):
            read_delivery(project)

    def test_truncation_without_dbf_format_metadata_is_rejected(self):
        self.assertFalse(_equivalent('x'*253,'x'*253+' source evidence'))

    def test_incomplete_encoded_character_is_not_accepted_as_evidence(self):
        self.assertFalse(_equivalent('甲'*84,'甲'*84+'乙 source evidence',
                                     dbf_width=254,dbf_encoding='UTF-8'))

    def test_reduced_dbf_width_cannot_disguise_truncated_evidence(self):
        self.assertFalse(_equivalent('a'*10,'a'*12,dbf_width=10,dbf_encoding='UTF-8'))

    def test_multiple_inherited_empty_strings_survive_copy_and_geometry_save(self):
        fixture(self.root,blank=True,blank_value='')
        project=load(self.root,False)
        delivery=read_delivery(project)
        create_working_copy(project,delivery,self.root/'work')
        session=EditSession(project)
        layer=session.begin('IMB')
        feature=next(layer.getFeatures())
        session.change_geometry(feature.id(),QgsGeometry.fromWkt('POINT (122.0011 1.0001)'))
        session.save()
        self.assertEqual([r['fields']['CODE'] for r in read_working_delivery(project)['records'].values() if r['role']=='IMB'],['',''])
        session.dispose()

    def test_inherited_null_code_geometry_can_save_undo_and_reopen(self):
        fixture(self.root,blank=True)
        project = load(self.root,False)
        delivery = read_delivery(project)
        original = {r['handle']:ref for ref,r in delivery['records'].items()}
        hashes = {p:hashlib.sha256(p.read_bytes()).hexdigest() for p in self.root.rglob('*') if p.is_file()}
        created = create_working_copy(project,delivery,self.root/'work')
        session = EditSession(project)
        layer = session.begin('IMB')
        feature = next(f for f in layer.getFeatures() if f['HANDLE']=='HOME-A')
        before = QgsGeometry(feature.geometry())
        moved = QgsGeometry.fromWkt('POINT (122.0011 1.0001)')
        session.change_geometry(feature.id(),moved)
        layer.undoStack().undo()
        self.assertTrue(layer.getFeature(feature.id()).geometry().isGeosEqual(before))
        layer.undoStack().redo()
        session.save()
        self.assertIsNone(read_working_delivery(project)['records'][original['HOME-A']]['fields']['CODE'])
        session.dispose()
        project.clear()
        self.assertTrue(project.read(str(created['project'])))
        result=read_working_delivery(project)
        self.assertEqual(set(result['records']),set(delivery['records']))
        self.assertEqual({r['fields']['CODE'] for r in result['records'].values() if r['role']=='IMB'},{None})
        self.assertTrue(all(hashlib.sha256(p.read_bytes()).hexdigest()==digest for p,digest in hashes.items()))

    def test_native_saves_cannot_create_blank_code_or_change_identity(self):
        fixture(self.root,blank=True)
        project=load(self.root,False)
        create_working_copy(project,read_delivery(project),self.root/'work')
        session=EditSession(project)
        layer=session.begin('IMB')
        inherited=next(layer.getFeatures())
        layer.changeAttributeValue(inherited.id(),layer.fields().indexFromName('CODE'),'')
        self.assertFalse(layer.commitChanges())
        session.rollback()
        for name,value in [('fw_uuid','ffffffff-ffff-ffff-ffff-ffffffffffff'),('HANDLE','forged'),('fw_origin','MANUAL')]:
            layer=session.begin('IMB')
            layer.changeAttributeValue(inherited.id(),layer.fields().indexFromName(name),value)
            self.assertFalse(layer.commitChanges())
            session.rollback()
        layer=session.begin('IMB')
        fid=session.add_geometry(QgsGeometry.fromWkt('POINT (122.1 1.1)'))
        layer.changeAttributeValue(fid,layer.fields().indexFromName('CODE'),None)
        with self.assertRaises(ValueError):
            session.save()
        self.assertFalse(layer.commitChanges())
        session.rollback()
        session.dispose()


if __name__=='__main__':
    SCRATCH=Path(sys.argv.pop(1)).resolve()
    SCRATCH.mkdir(parents=True,exist_ok=True)
    application=QgsApplication([],False)
    application.initQgis()
    unittest.main(verbosity=2)
