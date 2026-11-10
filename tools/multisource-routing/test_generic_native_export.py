"""Run with native python-qgis-ltr.bat; never touches an interactive QGIS project."""
import argparse
from copy import deepcopy
import hashlib
import importlib
import json
import os
from pathlib import Path
import shutil
import sys
from uuid import uuid4


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--with-image', action='store_true')
    parser.add_argument('--results-job', type=Path)
    parser.add_argument('--fixture-results', action='store_true', help='Synthetic writer fixture; does not claim solver feasibility.')
    parser.add_argument('--currency', default='IDR')
    args = parser.parse_args()
    out = args.output.resolve(); out.mkdir(parents=True, exist_ok=True)
    if out.drive.lower() != 'c:': raise ValueError('TEST_OUTPUT_MUST_BE_ON_C_DRIVE')
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'
    os.environ['QGIS_CUSTOM_CONFIG_PATH'] = str(out/'isolated-profile')
    sys.stdout.reconfigure(encoding='utf8')
    engine = Path.home()/'AppData/Roaming/QGIS/QGIS3/profiles/default/python/plugins/fiberweave/engine'
    sys.path[:0] = [str(Path(__file__).parent), str(engine/'cold_runtime'), str(engine/'vendor')]
    import scripts.build_qgis_project
    import cad2gis.design
    cad2gis.design.__path__.insert(0, str(Path(__file__).with_name('engine_overrides')))
    from qgis.core import QgsApplication, QgsProject, QgsMapSettings, QgsMapRendererParallelJob
    from qgis.PyQt.QtCore import QSize
    from qgis.PyQt.QtGui import QColor
    from shapely.geometry import box, Point, LineString, mapping
    from osgeo import gdal, osr
    export = importlib.import_module('generic_native_export')
    from cad2gis.design.multisource_routing_job import verify_native_export
    app = QgsApplication([], False); app.initQgis()
    def dump(path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, ensure_ascii=False, indent=2), 'utf8')
    def row(code, geom, **props):
        return dict(type='Feature', properties=dict(CODE=code, **props), geometry=mapping(geom))
    try:
        request = dict(project_id='jakarta-three-buildings', project_name='三栋楼通用工程',
            output_directory=str(out), metric_crs='EPSG:32748', prepared_directory=str(out/'prepared'),
            solver_directory=str(out/'solve'), input_directory=str(out/'fixed-inputs'), currency=args.currency)
        if args.results_job:
            original = args.results_job.resolve()
            for folder in ('prepared', 'fixed-inputs', 'solve'):
                shutil.copytree(original/folder, out/folder)
            request.update(project_id='native-real-generic', project_name='通用求解成果原生复核')
        else:
            buildings = [row(f'IMB{i}', box(500000+20*i,9000020,500010+20*i,9000030)) for i in range(1,4)]
            dump(out/'prepared/design-surfaces.json', dict(crs='EPSG:32748', layers=dict(
                buildings=buildings, roads=[row('ROAD',box(500000,9000000,500100,9000008))],
                design_scope=[row('SCOPE',box(500000,9000000,500100,9000060))],
                routing_surface_candidates=[row('OPEN',box(500000,9000008,500100,9000060))],
                unknown_ground=[row('UNKNOWN',box(500080,9000040,500090,9000050))], obstacles_static=[]),
                manual_revision=dict(passage_add_candidates=[row('MANUAL',box(500000,9000010,500010,9000012))])))
            dump(out/'fixed-inputs/original-records.json', dict(crs='EPSG:32748', layers=dict(
                SITE=[row('CENTRAL-PM',Point(500010,9000010),TYPE='PM')],
                IMB=[row(f'IMB{i}',Point(500005+20*i,9000025),NB_LOC_TOT=4) for i in range(1,4)],
                BOITE=[row(f'PBO{i}',Point(500006+20*i,9000025),TYPE='PBO') for i in range(1,4)],
                PTECH=[], CABLE=[], INFRASTRUCTURE=[], ZPM=[], ZNRO=[])))
        source_image = None
        if args.fixture_results:
            from cad2gis.design.eight_layer_output import load_schema
            schema = load_schema()
            facts = json.loads((out/'fixed-inputs/original-records.json').read_text('utf8'))
            layers = {}
            for layer, rows in facts['layers'].items():
                layers[layer] = []
                for record in rows:
                    props = dict.fromkeys(schema[layer]); props.update(record['properties'])
                    layers[layer].append(dict(properties=props, geometry=deepcopy(record['geometry'])))
            def canonical(layer, code, geometry, **values):
                props = dict.fromkeys(schema[layer]); props.update(CODE=code, **values)
                return dict(properties=props, geometry=mapping(geometry))
            layers['PTECH'] = [canonical('PTECH','PT0',Point(500010,9000010),TYPE='CHAMBRE')]
            for i in range(1,4):
                pbo = layers['BOITE'][i-1]['properties']; pbo.update(CODE_PTC=f'PT{i}',REF_PM='CENTRAL-PM')
                point = Point(500006+20*i,9000025)
                layers['PTECH'].append(canonical('PTECH',f'PT{i}',point,TYPE='IMMEUBLE'))
                line = LineString([(500010,9000010), point.coords[0]])
                layers['CABLE'].append(canonical('CABLE',f'C{i}',line,ORIGINE='CENTRAL-PM',EXTREMITE=f'PBO{i}',
                    CODE_INFRA=f'INF{i}',REF_PM='CENTRAL-PM',LONGUEUR=line.length,MODE_POSE='SOUTERRAIN'))
                layers['INFRASTRUCTURE'].append(canonical('INFRASTRUCTURE',f'INF{i}',line,ORIGINE='PT0',EXTREMITE=f'PT{i}',
                    TYPE='SOUTERRAIN',LONGUEUR=line.length))
            layers['ZPM'] = [canonical('ZPM','CENTRAL-PM',box(500000,9000000,500100,9000060),REF_SRO='CENTRAL-PM',NB_PRISES=12)]
            package = dict(crs='EPSG:32748',schema=schema,layers=layers,fixture_basis='SYNTHETIC_NATIVE_EXPORT_ONLY_NOT_SOLVER_FEASIBILITY')
            for mode, cost in [('COST',1000.),('LENGTH',1100.)]:
                dump(out/'solve/delivery'/mode/'design-records.json',package)
                dump(out/'solve/delivery'/mode/'accounting.json',dict(total_cost=cost,currency=args.currency))
        if args.with_image:
            source_image = out.parent/(out.name+'-source.tif')
            ds = gdal.GetDriverByName('GTiff').Create(str(source_image), 8, 8, 3, gdal.GDT_Byte)
            ds.SetGeoTransform([500000,12.5,0,9000060,0,-7.5])
            crs = osr.SpatialReference(); crs.ImportFromEPSG(32748); ds.SetProjection(crs.ExportToWkt())
            for i in (1,2,3): ds.GetRasterBand(i).Fill(160)
            ds = None
            before = hashlib.sha256(source_image.read_bytes()).hexdigest()
            request['local_geotiff'] = str(source_image)
        require_results = bool(args.results_job or args.fixture_results)
        proof = export.export_generic(request, require_results=require_results)
        assert proof['native_export_verified']
        assert verify_native_export(out, require_results=require_results)['native_export_verified']
        project = QgsProject(); assert project.read(str(out/'通行网络与待核项.qgz'))
        assert project.crs().authid() == 'EPSG:32748'
        assert project.title() == request['project_name']+' · 通行网络与待核项'
        assert all(layer.isValid() for layer in project.mapLayers().values())
        for layer in project.mapLayers().values():
            source = Path(layer.source().split('|')[0])
            if source.is_file(): assert source.resolve().is_relative_to(out)
        buildings = next(l for l in project.mapLayers().values() if l.name() == '建筑占地面：导入边界')
        data = json.loads((out/'prepared/design-surfaces.json').read_text('utf8'))
        facts = json.loads((out/'fixed-inputs/original-records.json').read_text('utf8'))
        assert buildings.featureCount() == len(data['layers']['buildings'])
        if not args.results_job: assert buildings.featureCount() == 3
        roles = next(l for l in project.mapLayers().values() if l.name() == '原固定资产：坐标不变')
        assert roles.renderer().type() == 'categorizedSymbol'
        fixed_count = len(facts['layers']['SITE'])+len(facts['layers']['IMB'])+sum(r.get('properties',r).get('TYPE') == 'PBO' for r in facts['layers']['BOITE'])
        assert roles.featureCount() == fixed_count
        if not args.results_job:
            assert roles.featureCount() == 7
            assert any(l.name() == '未知地面：阻止通行' for l in project.mapLayers().values())
        if not args.with_image: assert all(l.providerType() not in ('gdal','wms') for l in project.mapLayers().values())
        settings = QgsMapSettings(); settings.setDestinationCrs(project.crs())
        settings.setLayers([node.layer() for node in project.layerTreeRoot().findLayers() if node.isVisible()])
        settings.setExtent(project.viewSettings().defaultViewExtent())
        settings.setOutputSize(QSize(1000,600)); settings.setBackgroundColor(QColor('white'))
        renderer = QgsMapRendererParallelJob(settings); renderer.start(); renderer.waitForFinished()
        assert renderer.renderedImage().save(str(out/'surface-native-preview.png'))
        project.clear(); del project, renderer, settings, buildings, roles
        if source_image:
            assert hashlib.sha256(source_image.read_bytes()).hexdigest() == before
            assert any(name.endswith('.tif') for name in proof['assets_sha256'])
        if require_results:
            result = json.loads((out/'multisource-result.json').read_text('utf8'))
            assert result['currency'] == args.currency
            assert all(len(row) == 3 for row in result['metrics'])
            assert all(mode in result['candidates'] for mode in ('COST','LENGTH'))
            if args.fixture_results:
                assert [result['candidates'][m]['total_cost'] for m in ('COST','LENGTH')] == [1000.,1100.]
                assert all(result['candidates'][m]['pending_required_attribute_count'] > 0 for m in ('COST','LENGTH'))
            for mode in ('COST','LENGTH'):
                p = QgsProject(); assert p.read(str(out/f'候选_{mode}.qgz'))
                assert p.crs().authid() == 'EPSG:32748'
                business = [l for l in p.mapLayers().values() if l.name() in ('SITE','BOITE','PTECH','IMB','CABLE','INFRASTRUCTURE','ZPM','ZNRO')]
                assert len(business) == 8 and sum(len(l.fields())-int('fid' in l.fields().names()) for l in business) == 141
                assert all(l.isValid() for l in p.mapLayers().values()); p.clear(); del p
        portable = out.parent/(out.name+'-moved-'+uuid4().hex[:8])
        shutil.copytree(out, portable)
        assert verify_native_export(portable, require_results=require_results)['native_export_verified']
        for name in proof['files_sha256']:
            p = QgsProject(); assert p.read(str(portable/name))
            assert all(l.isValid() for l in p.mapLayers().values())
            for layer in p.mapLayers().values():
                source = Path(layer.source().split('|')[0])
                if source.is_file(): assert source.resolve().is_relative_to(portable)
            p.clear(); del p
        asset = portable/'prepared/design-surfaces.json'
        old = asset.read_bytes(); asset.write_bytes(old+b'\n')
        try:
            verify_native_export(portable, require_results=require_results)
        except ValueError as exc:
            assert 'MISSING_OR_CHANGED' in str(exc)
        else:
            raise AssertionError('MUTATED_SURFACE_ASSET_ACCEPTED')
        asset.write_bytes(old)
        assert verify_native_export(portable, require_results=require_results)['native_export_verified']
        report = dict(status='PASS', project_crs='EPSG:32748', invalid_layers=0,
            optional_image=bool(source_image), require_results=require_results, native_export_verified=True,
            moved_directory_reopen=True, changed_assets_rejected=True)
        dump(out/'generic-native-test-proof.json', report)
        print(json.dumps(report), flush=True)
    finally:
        app.exitQgis()


if __name__ == '__main__': main()
