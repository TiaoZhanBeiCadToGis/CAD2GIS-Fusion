"""Build and relocate-check existing corpus results using the installed PyQGIS."""
import argparse,gc,json,os,shutil,sys,tempfile
from pathlib import Path
os.environ['QT_QPA_PLATFORM']='offscreen'
PROJECT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(PROJECT))
from qgis.core import QgsApplication,QgsProject
from qgis.PyQt.QtGui import QFontDatabase
from build_qgis_project import build


def main():
    p=argparse.ArgumentParser();p.add_argument('phase',type=Path,nargs='?');p.add_argument('--delivery',type=Path);p.add_argument('--ids',nargs='*');p.add_argument('--rebuild',action='store_true');p.add_argument('--refresh-business',action='store_true',help='Refresh business styles/views, preserving an existing source CAD project; validate both again');a=p.parse_args()
    if bool(a.phase)==bool(a.delivery):p.error('Choose a corpus phase OR --delivery')
    app=QgsApplication([],False);app.initQgis()
    # Windows Qt offscreen starts with an empty font database. Explicitly load
    # installed fonts, otherwise even Latin labels render as missing-glyph boxes.
    if os.name=='nt' and not QFontDatabase().families():
        for name in ('arial.ttf','arialbd.ttf','msyh.ttc'):
            path=Path(os.environ.get('WINDIR','C:/Windows'))/'Fonts'/name
            if path.exists():QFontDatabase.addApplicationFont(str(path))
    failed=False
    if a.delivery:
        m=json.loads((a.delivery/'conversion_manifest.json').read_text(encoding='utf8'))
        packages=[(a.delivery,dict(id=a.delivery.name,status='COMPLETED',source_sha256=m['source']['sha256']))]
    else:
        packages=[(r.parent/'delivery',json.loads(r.read_text(encoding='utf8'))) for r in sorted(a.phase.glob('*/result.json'))]
    for root,row in packages:
        if row['status']!='COMPLETED' or (a.ids and row['id'] not in a.ids):continue
        report_path=root/'qgis-validation.json'
        if report_path.exists() and not (a.rebuild or a.refresh_business):continue
        try:
            gpkg=next((root/'gpkg').glob('*.gpkg'))
            report=build(gpkg.resolve(),(root/'FiberWeave.qgz').resolve(),(root/'qgis-preview.png').resolve(),
                         profile='auto',basemap_mode='off',shape_dir=(root/'Shape').resolve())
            if (root/'audit/source_cad/source-accounting.json').exists():
                if a.refresh_business and (root/'SourceCAD.qgz').exists():
                    accounting=json.loads((root/'audit/source_cad/source-accounting.json').read_text(encoding='utf8'))
                    report['source_cad'] = dict(expected_features=accounting.get('exported_feature_count', accounting['exported_record_count']),
                        expected_source_occurrences=accounting['exported_record_count'], unsupported=accounting['unsupported_record_count'])
                else:
                    from build_source_cad_project import build_source_project
                    report['source_cad'] = build_source_project(root)
            with tempfile.TemporaryDirectory(prefix='fiberweave-qgis-reload-') as temp:
                moved=Path(temp)
                shutil.copy2(root/'FiberWeave.qgz',moved/'FiberWeave.qgz')
                shutil.copytree(root/'Shape',moved/'Shape')
                shutil.copytree(root/'gpkg',moved/'gpkg')
                check=QgsProject();loaded=check.read(str(moved/'FiberWeave.qgz'))
                layers=list(check.mapLayers().values())
                invalid=[layer.name() for layer in layers if not layer.isValid()]
                escaped=[layer.name() for layer in layers if not Path(layer.source().split('|')[0]).resolve().is_relative_to(moved.resolve())]
                report['relocation_check']={'read_ok':loaded,'invalid_layers':invalid,'outside_package':escaped,'layer_count':len(layers)}
                report['passed']=bool(loaded and report['read_ok'] and len(layers)==8 and not invalid and not escaped)
                check.clear()
                layers.clear()
                del check
                if 'source_cad' in report:
                    shutil.copy2(root/'SourceCAD.qgz', moved/'SourceCAD.qgz')
                    shutil.copytree(root/'audit/source_cad', moved/'audit/source_cad')
                    check = QgsProject(); loaded = check.read(str(moved/'SourceCAD.qgz'))
                    layers = list(check.mapLayers().values())
                    invalid = [l.name() for l in layers if not l.isValid()]
                    escaped = [l.name() for l in layers if not Path(l.source().split('|')[0]).resolve().is_relative_to(moved.resolve())]
                    count = sum(l.featureCount() for l in layers)
                    source_ok = bool(loaded and not invalid and not escaped and count==report['source_cad']['expected_features'])
                    report['source_cad'].update(passed=source_ok, read_ok=loaded, invalid_layers=invalid, outside_package=escaped, reloaded_features=count)
                    report['passed'] &= source_ok
                    check.clear(); layers.clear(); del check
                if (root/'Location.qgz').exists():
                    shutil.copy2(root/'Location.qgz',moved/'Location.qgz')
                    (moved/'audit').mkdir(exist_ok=True)
                    for context in (root/'audit').glob('location-*.geojson'):
                        shutil.copy2(context,moved/'audit'/context.name)
                    check=QgsProject();loaded=check.read(str(moved/'Location.qgz'))
                    layers=list(check.mapLayers().values())
                    invalid=[l.name() for l in layers if not l.isValid()]
                    escaped=[l.name() for l in layers if not Path(l.source().split('|')[0]).resolve().is_relative_to(moved.resolve())]
                    location_ok=bool(loaded and layers and not invalid and not escaped)
                    report['location_relocation_check']=dict(passed=location_ok,read_ok=loaded,invalid_layers=invalid,outside_package=escaped)
                    report['passed'] &= location_ok
                    check.clear();layers.clear();del check
            report['engineering_approval']=False
            report['preview_fonts_available']=QFontDatabase().families()
            report['source_sha256']=row['source_sha256']
        except Exception as exc:report={'passed':False,'error':str(exc),'engineering_approval':False}
        report_path.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
        from cad2gis.delivery_workflow import write_workflow,save
        manifest_path=root/'conversion_manifest.json'
        manifest=json.loads(manifest_path.read_text(encoding='utf8'))
        workflow=write_workflow(root,manifest)
        manifest['artifacts'].update(workflow['artifacts'])
        save(manifest_path,manifest)
        print(row['id'],report['passed'],report.get('error',''),flush=True)
        failed |= not report['passed']
    QgsProject.instance().clear()
    gc.collect()
    app.exitQgis()
    return int(failed)
if __name__=='__main__':
    if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(encoding='utf8',errors='replace')
    raise SystemExit(main())
