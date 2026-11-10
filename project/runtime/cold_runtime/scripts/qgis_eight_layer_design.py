"""Native field-controlled GIS export; preserves unmeasured indoor records."""
import gc
import hashlib
import json
from pathlib import Path
import shutil
import sys
import zipfile
from xml.etree import ElementTree

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import scripts.qgis_shared_homepass_preview  # QGIS/Qt DLL bootstrap
from qgis.core import (Qgis, QgsApplication, QgsProject, QgsVectorLayer, QgsField,
    QgsFeature, QgsGeometry, QgsVectorFileWriter, QgsCoordinateReferenceSystem,
    QgsReferencedRectangle, QgsMapSettings, QgsMapRendererParallelJob, QgsRasterLayer,
    QgsRelation, QgsRelationContext, QgsVariantUtils, QgsVectorLayerSimpleLabeling, QgsWkbTypes)
from qgis.PyQt.QtCore import QVariant, QSize
from qgis.PyQt.QtGui import QColor,QFont,QFontDatabase
from scripts.build_qgis_project import _default_style, _configure_attribute_table

ORDER = ('SITE', 'BOITE', 'PTECH', 'IMB', 'INFRASTRUCTURE', 'CABLE', 'ZPM', 'ZNRO')
TYPES = dict(Text=QVariant.String, Integer=QVariant.LongLong, Double=QVariant.Double)


def cleaned(value):
    return None if QgsVariantUtils.isNull(value) else value


def save(layer, target, driver, name, project, *, append=False):
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = driver; options.fileEncoding = 'UTF-8'; options.layerName = name
    if append: options.actionOnExistingFile = QgsVectorFileWriter.CreateOrOverwriteLayer
    result = QgsVectorFileWriter.writeAsVectorFormatV3(layer, str(target), project.transformContext(), options)
    if result[0] != QgsVectorFileWriter.NoError: raise RuntimeError('EIGHT_LAYER_WRITE:'+str(result))


def design_labels(layer):
    if not layer.labeling():return
    settings=layer.labeling().settings();fmt=settings.format()
    fmt.setFont(QFont('Arial'));fmt.setSize(7.0);settings.setFormat(fmt)
    # Keep the full canonical CODE in attributes; display compact codes at
    # neighborhood scale, full codes when zoomed in. No fake geometry offsets.
    if layer.name() in ('BOITE','IMB'):
        compact="coalesce(\"TYPE\",'BOX') || '-' || right(\"CODE\",4)" if layer.name()=='BOITE' else "right(\"CODE\",4)"
        settings.fieldName='CASE WHEN @map_scale < 500 THEN "CODE" ELSE '+compact+' END';settings.isExpression=True
    layer.setLabeling(QgsVectorLayerSimpleLabeling(settings))


def normalise_unmeasured_geometry(path, name, package):
    """QGIS may serialize an unset geometry as EMPTY; persist actual NULLs."""
    keys={r['properties']['CODE'] for r in package['layers'][name] if r['geometry'] is None}
    if not keys:return
    from osgeo import ogr
    ds=ogr.Open(str(path),1)
    if ds is None:raise ValueError('EIGHT_LAYER_NULL_NORMALIZATION_OPEN')
    layer=ds.GetLayerByName(name) or ds.GetLayer(0)
    for feature in layer:
        if feature.GetField('CODE') in keys:
            feature.SetGeometry(None)
            if layer.SetFeature(feature)!=0:raise ValueError('EIGHT_LAYER_NULL_NORMALIZATION_WRITE')
    layer=None;ds=None


def make_memory(package, name, *, short=False):
    kind = 'Point' if name in ('SITE','BOITE','PTECH','IMB') else 'LineString' if name in ('CABLE','INFRASTRUCTURE') else 'MultiPolygon'
    layer = QgsVectorLayer(kind+'?crs='+package['crs'], name, 'memory')
    provider = layer.dataProvider(); schema = package['schema'][name]
    provider.addAttributes([QgsField(f['dbf_name'] if short else k, TYPES[f['type']], '',
        f['width'], f['precision'], f['description']) for k,f in schema.items()])
    layer.updateFields(); features = []
    for row in package['layers'][name]:
        feature = QgsFeature(layer.fields())
        feature.setAttributes([row['properties'][k] for k in schema])
        if name in ('ZPM','ZNRO') and (row['geometry'] is None or row['geometry']['type'] not in ('Polygon','MultiPolygon')):
            raise ValueError('EIGHT_LAYER_GEOMETRY_TYPE:'+name)
        if row['geometry'] is not None:
            # fromJson is not available in all supported QGIS Python builds.
            from osgeo import ogr
            geometry = ogr.CreateGeometryFromJson(json.dumps(row['geometry']))
            qg = QgsGeometry(); qg.fromWkb(bytes(geometry.ExportToWkb()))
            if name in ('ZPM','ZNRO'):
                if qg.isNull() or qg.isEmpty() or not qg.isGeosValid():raise ValueError('EIGHT_LAYER_GEOMETRY_TYPE:'+name)
                if not qg.isMultipart() and not qg.convertToMultiType():raise ValueError('EIGHT_LAYER_MULTIPOLYGON_PROMOTION:'+name)
            feature.setGeometry(qg)
        features.append(feature)
    if features and not provider.addFeatures(features)[0]: raise RuntimeError('EIGHT_LAYER_FEATURES:'+name)
    layer.updateExtents(); return layer


def validate_layer(layer, package, name, *, short=False):
    if not layer.isValid() or layer.featureCount()!=len(package['layers'][name]): raise ValueError('EIGHT_LAYER_COUNT:'+name)
    if layer.crs()!=QgsCoordinateReferenceSystem(package['crs']):raise ValueError('EIGHT_LAYER_CRS:'+name)
    schema = package['schema'][name]
    expected_names = [f['dbf_name'] if short else k for k,f in schema.items()]
    actual_names = layer.fields().names()
    # GPKG adds its primary-key fid; no business field is omitted or renamed.
    actual_business = [n for n in actual_names if n!='fid']
    if actual_business != expected_names: raise ValueError('EIGHT_LAYER_FIELDS:'+name+str(actual_business))
    actual = {str(f['CODE']):f for f in layer.getFeatures()}; nulls = 0
    for row in package['layers'][name]:
        feature = actual[row['properties']['CODE']]
        for field, meta in schema.items():
            physical = meta['dbf_name'] if short else field
            expected, value = row['properties'][field], cleaned(feature[physical])
            if expected is None:
                if value is not None: raise ValueError('EIGHT_LAYER_NULL_VALUE:'+name+'.'+field)
            elif meta['type']=='Double':
                epsilon = max(1e-12,.51*10**(-meta['precision']))
                if value is None or abs(expected-value)>epsilon: raise ValueError('EIGHT_LAYER_NUMERIC_VALUE:'+field)
            elif value!=expected: raise ValueError('EIGHT_LAYER_ATTRIBUTE_VALUE:'+name+'.'+field)
        if row['geometry'] is None:
            if not feature.geometry().isNull(): raise ValueError('EIGHT_LAYER_FAKE_GEOMETRY')
            nulls += 1
        else:
            actual_geometry=feature.geometry()
            if actual_geometry.isNull() or actual_geometry.isEmpty(): raise ValueError('EIGHT_LAYER_LOST_GEOMETRY')
            from osgeo import ogr
            source=ogr.CreateGeometryFromJson(json.dumps(row['geometry']));expected_geometry=QgsGeometry()
            expected_geometry.fromWkb(bytes(source.ExportToWkb()))
            if name in ('ZPM','ZNRO') and (QgsWkbTypes.flatType(actual_geometry.wkbType()) not in (QgsWkbTypes.Polygon,QgsWkbTypes.MultiPolygon)
                    or not actual_geometry.isGeosValid() or not expected_geometry.isGeosValid()):
                raise ValueError('EIGHT_LAYER_GEOMETRY_INVALID:'+name)
            # Exact equality must precede tolerance snapping: a legitimate
            # micron-length geographic segment can collapse on a1e-9-degree
            # grid, causing two unchanged geometries to fail a false check.
            if not actual_geometry.isGeosEqual(expected_geometry):
                # Area storage is double precision without coordinate transforms.
                # A missing island/hole must never disappear under grid snapping.
                if name in ('ZPM','ZNRO'):raise ValueError('EIGHT_LAYER_GEOMETRY_PARITY:'+name)
                a=actual_geometry.snappedToGrid(1e-9,1e-9);b=expected_geometry.snappedToGrid(1e-9,1e-9)
                if a.isEmpty() or b.isEmpty() or not a.isGeosEqual(b):
                    raise ValueError('EIGHT_LAYER_GEOMETRY_PARITY:'+name)
            if row['geometry']['type']=='LineString':
                if actual_geometry.isMultipart():
                    parts=actual_geometry.asMultiPolyline()
                    if len(parts)!=1:raise ValueError('EIGHT_LAYER_GEOMETRY_PARTS:'+name)
                    xy=parts[0]
                else:xy=actual_geometry.asPolyline()
                wanted=row['geometry']['coordinates']
                if any(abs(xy[i].x()-wanted[j][0])>1e-9 or abs(xy[i].y()-wanted[j][1])>1e-9 for i,j in [(0,0),(-1,-1)]):
                    raise ValueError('EIGHT_LAYER_GEOMETRY_DIRECTION:'+name)
    return dict(records=layer.featureCount(), null_geometry=nulls, fields=actual_business, crs=layer.crs().authid())


def _build(package_path, folder, imagery=None):
    folder = Path(folder).resolve(); folder.mkdir(parents=True, exist_ok=False)
    package = json.loads(Path(package_path).read_text(encoding='utf-8'))
    project = QgsProject()
    project.setCrs(QgsCoordinateReferenceSystem(package.get('project_crs','EPSG:32629')))
    project.setFilePathStorage(Qgis.FilePathType.Relative)
    project.setTitle('PLAN 标准八层设计草案 · 属性与未确认项可查')
    business = project.layerTreeRoot().addGroup('设计成果：标准八层（草案待审核）')
    shape_dir = folder/'Shape'; shape_dir.mkdir()
    gpkg = folder/'design.gpkg'; checks = {}; loaded = {}; extent = None
    for i,name in enumerate(ORDER):
        memory = make_memory(package, name)
        save(memory, gpkg, 'GPKG', name, project, append=i>0)
        short = make_memory(package, name, short=True)
        shp = shape_dir/(name+'.shp'); save(short, shp, 'ESRI Shapefile', name, project)
        shp.with_suffix('.cpg').write_text('UTF-8', encoding='ascii')
        normalise_unmeasured_geometry(gpkg,name,package);normalise_unmeasured_geometry(shp,name,package)
        layer = QgsVectorLayer(str(gpkg)+'|layername='+name, name, 'ogr')
        portable = QgsVectorLayer(str(shp), name, 'ogr')
        checks[name] = dict(gpkg=validate_layer(layer,package,name), shape=validate_layer(portable,package,name,short=True))
        _default_style(layer);design_labels(layer); _configure_attribute_table(layer)
        # Full official names are visible in the primary GPKG-backed project.
        layer.setAbstract('PROVISIONAL design draft. Missing attributes and indoor geometry remain pending; see audit.json.')
        project.addMapLayer(layer,False); business.addLayer(layer); loaded[name]=layer
        _default_style(portable);design_labels(portable)
        for full,meta in package['schema'][name].items():
            portable.setFieldAlias(portable.fields().indexOf(meta['dbf_name']),full)
        portable.saveNamedStyle(str(shp.with_suffix('.qml')))
        portable.saveNamedMetadata(str(shp.with_suffix('.qmd')))
        if name in ('SITE','BOITE','IMB') and layer.featureCount():
            from qgis.core import QgsCoordinateTransform
            bounds=QgsCoordinateTransform(layer.crs(),project.crs(),project).transformBoundingBox(layer.extent())
            if extent is None: extent=bounds
            else: extent.combineExtentWith(bounds)
    relation=QgsRelation(QgsRelationContext(project));relation.setId('boite_upstream_cable');relation.setName('盒体上游光缆')
    relation.setReferencingLayer(loaded['BOITE'].id());relation.setReferencedLayer(loaded['CABLE'].id())
    relation.addFieldPair('CABLE_AMONT','CODE');project.relationManager().addRelation(relation)
    if not relation.isValid():raise ValueError('EIGHT_LAYER_QGIS_RELATION')
    backgrounds=[]
    if imagery:
        source=Path(imagery)
        for name in ('source_imagery.jpg','source_imagery.vrt','imagery-source.json'):
            shutil.copy2(source/name,folder/name)
        group=project.layerTreeRoot().addGroup('参考底图：影像日期待确认，不代表精确施工边界')
        raster=QgsRasterLayer(str(folder/'source_imagery.vrt'),'独立公开影像（参考）','gdal')
        if not raster.isValid():raise ValueError('EIGHT_LAYER_IMAGERY')
        project.addMapLayer(raster,False);group.addLayer(raster);backgrounds.append(raster)
    if extent is None:raise ValueError('EIGHT_LAYER_NO_EXTENT')
    extent.scale(1.12);project.viewSettings().setDefaultViewExtent(QgsReferencedRectangle(extent,project.crs()))
    qgz=folder/'PLAN_标准八层设计草案.qgz';project.setFileName(str(qgz));assert project.write()
    for name in ORDER:
        for suffix in ('.shp','.shx','.dbf','.prj','.cpg','.qml','.qmd'):
            if not (shape_dir/(name+suffix)).is_file():raise ValueError('EIGHT_LAYER_SIDECAR:'+name+suffix)
    reopened=QgsProject();assert reopened.read(str(qgz))
    if not all(v.isValid() for v in reopened.mapLayers().values()):raise ValueError('EIGHT_LAYER_REOPEN')
    tree=reopened.layerTreeRoot().findGroup('设计成果：标准八层（草案待审核）')
    if [n.layer().name() for n in tree.findLayers()]!=list(ORDER):raise ValueError('EIGHT_LAYER_BUSINESS_TREE')
    reopened_checks={name:validate_layer(next(layer for layer in reopened.mapLayers().values()if layer.name()==name),package,name)for name in ORDER}
    with zipfile.ZipFile(qgz) as z:
        xml=ElementTree.fromstring(z.read(next(n for n in z.namelist() if n.endswith('.qgs'))))
        paths=[e.text for e in xml.findall('.//projectlayers/maplayer/datasource')]
        if any(not p or Path(p.split('|')[0]).is_absolute() for p in paths):raise ValueError('EIGHT_LAYER_ABSOLUTE_PATH')
    settings=QgsMapSettings();settings.setLayers([*loaded.values(),*backgrounds]);settings.setDestinationCrs(project.crs())
    settings.setExtent(extent);settings.setOutputSize(QSize(1900,1200));settings.setBackgroundColor(QColor('white'))
    job=QgsMapRendererParallelJob(settings);job.start();job.waitForFinished();assert job.renderedImage().save(str(folder/'PLAN_八层设计预览.png'))
    # Copy only generated package files. Never move or touch the original run.
    target=folder.parent/'portability-check'/folder.name;target.parent.mkdir(exist_ok=True)
    shutil.copytree(folder,target)
    moved=QgsProject();assert moved.read(str(target/qgz.name))
    if not all(v.isValid() for v in moved.mapLayers().values()):raise ValueError('EIGHT_LAYER_MOVED_REOPEN')
    moved_checks={name:validate_layer(next(layer for layer in moved.mapLayers().values()if layer.name()==name),package,name)for name in ORDER}
    moved_shape_checks={}
    for name in ORDER:
        moved_shape=QgsVectorLayer(str(target/'Shape'/(name+'.shp')),name,'ogr')
        moved_shape_checks[name]=validate_layer(moved_shape,package,name,short=True)
        del moved_shape
    report=dict(status='PASS',business_layers=list(ORDER),checks=checks,relative_paths=True,
        reopened_geometry_parity=True,moved_geometry_parity=True,moved_shape_geometry_parity=True,
        reopened_checks=reopened_checks,moved_checks=moved_checks,moved_shape_checks=moved_shape_checks,
        moved_folder_reopen=True,qgis_version=Qgis.QGIS_VERSION,official_acceptance=False,
        retained_unmeasured_cable_records=checks['CABLE']['gpkg']['null_geometry'],project_crs=project.crs().authid())
    (folder/'native-verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print({k:report[k] for k in ['status','business_layers','retained_unmeasured_cable_records']},flush=True)
    moved.clear();reopened.clear();project.clear();del moved,reopened,project,job,settings,loaded
    gc.collect();return report


def run(package_path,folder,imagery=None):
    app=QgsApplication([],False);app.initQgis()
    for path in ('C:/Windows/Fonts/arial.ttf','C:/Windows/Fonts/msyh.ttc'):
        if Path(path).is_file():QFontDatabase.addApplicationFont(path)
    try:return _build(package_path,folder,imagery)
    finally:
        gc.collect();app.exitQgis()


if __name__=='__main__':run(sys.argv[1],sys.argv[2],sys.argv[3] if len(sys.argv)>3 else None)
