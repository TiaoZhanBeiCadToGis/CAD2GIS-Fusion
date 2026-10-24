"""Keep native renderers/labels; create full and comparable-detail QGIS views."""
import os,sys,json,shutil
from pathlib import Path
os.environ['QT_QPA_PLATFORM']='offscreen'
from qgis.core import (QgsApplication,QgsProject,QgsVectorLayer,QgsCoordinateReferenceSystem,QgsCoordinateTransform,QgsRectangle,QgsReferencedRectangle,QgsMapSettings,QgsMapRendererSequentialJob)
from qgis.PyQt.QtCore import QSize
from qgis.PyQt.QtGui import QColor,QFontDatabase
from osgeo import ogr
from shapely.geometry import box
from shapely.affinity import affine_transform
from conversion_benchmark_data import local_grid_matrix
ROOT=Path(__file__).resolve().parents[2];OLD=ROOT/'project/data/temp/conversion-benchmark-20261023';OUT=ROOT/'outputs/conversion-quality-20261023'
NAMES={'sky':'CAD To GIS Convert','zero2':'02CadGis','studio':'CAD to GIS Studio','mola':'Mola CAD2GIS','fiberweave':'FiberWeave'}
SOURCE_METHOD={'sky':'sky-oda','zero2':'zero2','studio':'studio','mola':'mola','fiberweave':'fiberweave'}
def save(p,d):p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(d,ensure_ascii=False,indent=2),encoding='utf-8')
def main():
    app=QgsApplication([],False);app.initQgis();results=[]
    # Qt's Windows offscreen backend does not discover system fonts. Register
    # installed fonts for all methods; leave layer font/style settings intact.
    for font in ['arial.ttf','arialbd.ttf','segoeui.ttf','msyh.ttc']:
        QFontDatabase.addApplicationFont('C:/Windows/Fonts/'+font)
    for d in ['projects','maps','screenshots']: (OUT/d).mkdir(parents=True,exist_ok=True)
    old_manifest=json.loads((ROOT/'outputs/conversion-benchmark-20261023/render-manifest.json').read_text(encoding='utf-8'))
    selected=sys.argv[1:] or ['Indonesia','Morocco']
    if selected!=['Indonesia','Morocco'] and (OUT/'native-projects.json').exists():
        results=[r for r in json.loads((OUT/'native-projects.json').read_text(encoding='utf8')) if r['sample'] not in selected]
    for sample in selected:
        for method in NAMES:
            if method=='mola' and sample=='Morocco':continue
            p=QgsProject.instance();p.clear();native=OUT/'runs'/SOURCE_METHOD[method]/sample
            if method=='fiberweave':assert p.read(str(native/'Shape'/f'{sample}.qgz'))
            elif method in ['sky','zero2']:assert p.read(str(native/f'{sample}-{SOURCE_METHOD[method]}.qgz'))
            else:
                native.mkdir(parents=True,exist_ok=True)
                if method=='mola':
                    target=native/'delivery.gpkg'
                    if not target.exists():shutil.copy2(OLD/'mola/Indonesia/run/delivery.gpkg',target)
                    paths=[target]
                else:paths=list(native.glob('*.gpkg'))
                assert paths,(sample,method)
                for path in paths:
                    ds=ogr.Open(str(path))
                    for ol in ds:
                        if ol.GetGeomType()==ogr.wkbNone or ol.GetName()=='layer_styles':continue
                        layer=QgsVectorLayer(f'{path}|layername={ol.GetName()}',ol.GetName(),'ogr');assert layer.isValid()
                        p.addMapLayer(layer)
                    ds=None
                layers=list(p.mapLayers().values());p.setCrs(layers[0].crs())
                extent=QgsRectangle();extent.setMinimal()
                for l in layers:
                    if l.featureCount()>0:extent.combineExtentWith(l.extent())
                extent.scale(1.05);p.viewSettings().setDefaultViewExtent(QgsReferencedRectangle(extent,p.crs()))
            all_layers=list(p.mapLayers().values());assert all(l.isValid() for l in all_layers)
            p.setTitle(f'{sample} | {NAMES[method]} | ORIGINAL OUTPUT')
            full=OUT/'projects'/f'{sample}-{method}-full.qgz';assert p.write(str(full))
            # Only the viewport changes below. No renderer, color, labels,
            # layer visibility or coordinate values are replaced.
            if sample=='Indonesia':raw=old_manifest['detail_extent']
            # Frozen manually checked physical boxes span x=617939.73..618052.53,
            # y=3706861.48..3706929.26. Use a surrounding source-CAD rectangle.
            else:raw=[617925,3706845,618068,3706945]
            if sample=='Morocco' and method=='fiberweave':raw=list(affine_transform(box(*raw),local_grid_matrix(sample)).bounds)
            crs=QgsCoordinateReferenceSystem('EPSG:3857' if sample=='Indonesia' else 'EPSG:26192')
            detail=QgsCoordinateTransform(crs,p.crs(),p).transformBoundingBox(QgsRectangle(*raw))
            p.viewSettings().setDefaultViewExtent(QgsReferencedRectangle(detail,p.crs()))
            detail_path=OUT/'projects'/f'{sample}-{method}-detail.qgz';assert p.write(str(detail_path))
            visible=p.layerTreeRoot().checkedLayers();vectors=[l for l in visible if isinstance(l,QgsVectorLayer)]
            settings=QgsMapSettings();settings.setDestinationCrs(p.crs());settings.setLayers(vectors)
            settings.setExtent(detail);settings.setOutputSize(QSize(1500,1050));settings.setOutputDpi(150);settings.setBackgroundColor(QColor('white'))
            job=QgsMapRendererSequentialJob(settings);job.start();job.waitForFinished()
            imagepath=OUT/'maps'/f'{sample}-{method}-detail.png';assert job.renderedImage().save(str(imagepath))
            labels=job.takeLabelingResults();placed=labels.allLabels() if labels else []
            label_data=[dict(text=l.labelText,layer_id=l.layerID,feature_id=l.featureId) for l in placed]
            row=dict(sample=sample,method=method,full=str(full),detail=str(detail_path),map=str(imagepath),crs=p.crs().authid(),extent=[detail.xMinimum(),detail.yMinimum(),detail.xMaximum(),detail.yMaximum()],native_styles_preserved=True,basemaps_omitted_only_from_offline_render=True,visible_labels=label_data,layers=[dict(name=l.name(),source=l.source(),visible=p.layerTreeRoot().findLayer(l.id()).isVisible(),labels=l.labelsEnabled() if isinstance(l,QgsVectorLayer) else False) for l in all_layers])
            results.append(row);print(sample,method,'native labels',len(label_data),flush=True)
    save(OUT/'native-projects.json',results);p.clear();sys.stdout.flush();os._exit(0)
if __name__=='__main__':main()
