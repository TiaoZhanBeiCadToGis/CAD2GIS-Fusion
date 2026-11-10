"""Isolated native-QGIS regression and optional live overzoom render.

Run with python-qgis-ltr.bat, --output C:/... [--render]. It does not open or
save any user project, change network settings, or modify frozen deliverables.
"""
from pathlib import Path
import argparse
import gc
import hashlib
import importlib.util
import json
import math
import os
import sys
import time
from urllib.parse import parse_qs, urlencode

ROOT = Path(__file__).resolve().parents[2]
ESRI = 'https://services.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}'
GOOGLE = 'https://mt1.google.com/vt/lyrs=y&x={x}&y={y}&z={z}'


def main():
    parser = argparse.ArgumentParser(); parser.add_argument('--output', type=Path, required=True); parser.add_argument('--render', action='store_true')
    args = parser.parse_args(); args.output.mkdir(parents=True, exist_ok=True)
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'
    os.environ['QGIS_CUSTOM_CONFIG_PATH'] = str((args.output/'isolated-profile').resolve())
    sys.stdout.reconfigure(encoding='utf8')
    sys.path.insert(0, str(ROOT/'project'))
    # The canonical builder registers Windows QGIS DLL directories before Qt.
    from scripts import build_qgis_project as builder
    from qgis.core import QgsApplication, QgsProject, QgsRasterLayer, QgsCoordinateReferenceSystem
    from qgis.gui import QgsMapCanvas
    from qgis.PyQt.QtWidgets import QMessageBox, QWidget
    from qgis_plugin.tracenet_cad2gis import presenter
    app = QgsApplication([], False, str(args.output/'isolated-profile')); app.initQgis()
    assert Path(QgsApplication.qgisSettingsDirPath()).resolve().is_relative_to(args.output.resolve())
    project = QgsProject.instance(); project.setCrs(QgsCoordinateReferenceSystem('EPSG:3857'))
    requested = []; responses = []
    if args.render:
        from qgis.core import QgsNetworkAccessManager, QgsNetworkRequestParameters, QgsNetworkReplyContent, QgsSettings
        from qgis.PyQt.QtNetwork import QNetworkRequest
        isolated = QgsSettings()
        assert Path(isolated.fileName()).resolve().is_relative_to(args.output.resolve())
        isolated.setValue('cache/directory', str((args.output/'network-cache').resolve()))
        isolated.sync()
        manager = QgsNetworkAccessManager.instance()
        manager.setupDefaultProxyAndCache()
        def capture(parameters):
            url = parameters.request().url().toString()
            if '/World_Imagery/MapServer/tile/' in url: requested.append(url)
        def received(reply):
            url = reply.request().url().toString()
            if '/World_Imagery/MapServer/tile/' not in url: return
            content = bytes(reply.content())
            responses.append({'url':url,'status':reply.attribute(QNetworkRequest.HttpStatusCodeAttribute),'bytes':len(content),'sha256':hashlib.sha256(content).hexdigest(),'jpeg':content.startswith(b'\xff\xd8\xff')})
        manager.requestAboutToBeCreated[QgsNetworkRequestParameters].connect(capture)
        manager.finished[QgsNetworkReplyContent].connect(received)
    warnings = []; QMessageBox.warning = lambda parent, title, text, *a: warnings.append(str(text))
    def raster(url, name, zoom):
        layer = QgsRasterLayer(urlencode({'type':'xyz','url':url,'zmin':0,'zmax':zoom}), name, 'wms')
        assert layer.isValid(), layer.error().message()
        project.addMapLayer(layer); return layer
    def zoom(layer): return int(parse_qs(layer.source())['zmax'][0])
    def check_existing_layers():
        project.clear(); project.setCrs(QgsCoordinateReferenceSystem('EPSG:3857'))
        esri = raster(ESRI, presenter.ESRI_LAYER, 23); identity = esri.id()
        esri.setOpacity(.37); esri.setCustomProperty('keep/user', 'untouched')
        project.layerTreeRoot().findLayer(identity).setItemVisibilityChecked(False)
        google = raster(GOOGLE, presenter.SATELLITE_LAYER, 23); google_source = google.source()
        custom = raster('https://example.invalid/custom/{z}/{y}/{x}', 'Custom imagery', 23); custom_source = custom.source()
        from osgeo import gdal, osr
        gdal.UseExceptions()
        local_path = args.output/'frozen-fixture.tif'; ds = gdal.GetDriverByName('GTiff').Create(str(local_path), 8, 8, 1, gdal.GDT_Byte)
        ds.SetGeoTransform((0,1,0,8,0,-1)); crs = osr.SpatialReference(); crs.ImportFromEPSG(3857); ds.SetProjection(crs.ExportToWkt()); ds.GetRasterBand(1).Fill(80); ds = None
        frozen = QgsRasterLayer(str(local_path), 'Esri frozen local input', 'gdal'); project.addMapLayer(frozen); frozen_source = frozen.source()
        before = len(project.mapLayers()); presenter.restore_basemaps(project)
        assert zoom(esri) == 18, ('existing canonical Esri was not repaired', esri.source())
        assert esri.id() == identity and abs(esri.opacity()-.37) < 1e-9 and esri.customProperty('keep/user') == 'untouched'
        assert not project.layerTreeRoot().findLayer(identity).itemVisibilityChecked()
        assert google.source() == google_source and custom.source() == custom_source and frozen.source() == frozen_source
        assert len(project.mapLayers()) == before+1
        presenter.restore_basemaps(project); assert len(project.mapLayers()) == before+1
    def check_new_layers():
        project.clear(); project.setCrs(QgsCoordinateReferenceSystem('EPSG:3857'))
        layer = builder._add_xyz(project, presenter.ESRI_LAYER, ESRI, False, max_zoom=23)
        assert layer and zoom(layer) == 18, 'canonical builder requested unavailable Esri high zoom'
        google = builder._add_xyz(project, 'Google unchanged', GOOGLE, False, max_zoom=23)
        assert zoom(google) == 23
        project.clear(); project.setCrs(QgsCoordinateReferenceSystem('EPSG:3857'))
        presenter.restore_basemaps(project)
        assert zoom(next(l for l in project.mapLayers().values() if l.name() == presenter.ESRI_LAYER)) == 18
    def check_panel():
        project.clear(); project.setCrs(QgsCoordinateReferenceSystem('EPSG:3857'))
        spec = importlib.util.spec_from_file_location('canonical_imagery_panel_test', ROOT/'tools/multisource-routing/imagery_panel.py')
        module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
        canvas = QgsMapCanvas(); host = QWidget(); host.canvas = canvas; panel = module.ImageryPanel(host)
        try:
            panel.add_esri(); layer = panel.current(); assert layer and zoom(layer) == 18
            identity = layer.id(); panel.add_esri()
            assert len(project.mapLayers()) == 1 and panel.current().id() == identity
            assert '18级' in panel.info.text() and '放大' in panel.info.text()
            presenter.restore_basemaps(project)
            canonical = [l for l in project.mapLayers().values() if parse_qs(l.source()).get('url') == [ESRI]]
            assert len(canonical) == 1 and canonical[0].id() == identity, 'restoration duplicated the panel Esri layer'
            class Iface:
                def mapCanvas(self): return canvas
            presenter.set_basemap(Iface(), 'esri')
            assert project.layerTreeRoot().findLayer(identity).itemVisibilityChecked()
            assert not warnings, warnings
        finally:
            panel.dispose(); panel.close(); canvas.close(); host.close()
    def check_full_builder():
        from osgeo import ogr, osr
        gpkg = args.output/'eight-layer-fixture.gpkg'; ds = ogr.GetDriverByName('GPKG').CreateDataSource(str(gpkg)); crs = osr.SpatialReference(); crs.ImportFromEPSG(3857)
        for name in builder.BUSINESS_ORDER:
            kind = ogr.wkbLineString if name in {'CABLE','INFRASTRUCTURE'} else ogr.wkbPolygon if name in {'ZPM','ZNRO'} else ogr.wkbPoint
            layer = ds.CreateLayer(name, srs=crs, geom_type=kind)
            for field in ['CODE','TYPE']: layer.CreateField(ogr.FieldDefn(field, ogr.OFTString))
            if name == 'SITE':
                feature = ogr.Feature(layer.GetLayerDefn()); feature.SetField('CODE','TEST-PM'); feature.SetField('TYPE','PM'); feature.SetGeometry(ogr.CreateGeometryFromWkt('POINT (-949411 3925070)')); layer.CreateFeature(feature)
        ds = None
        result = builder.build(gpkg, args.output/'eight-layer-fixture.qgz', None, profile='generic', project_instance=project)
        assert result['read_ok'] and not result['invalid_layers'], result
        layers = {layer.name():layer for layer in project.mapLayers().values()}
        assert zoom(layers[presenter.ESRI_LAYER]) == 18
        assert zoom(layers[presenter.SATELLITE_LAYER]) == 19
        assert zoom(layers[presenter.STREET_LAYER]) == 19
        assert set(builder.BUSINESS_ORDER) <= layers.keys()
    report = {'checks': [], 'user_projects_opened_or_saved': False, 'network_configuration_changed': False}
    for name, check in [('existing_canonical_repair_and_custom_google_local_preservation', check_existing_layers), ('new_builder_and_restore_cap', check_new_layers), ('imagery_panel_cap_and_no_duplicate', check_panel), ('full_eight_layer_builder_preserves_google_and_osm_zoom', check_full_builder)]:
        try:
            check(); report['checks'].append({'name':name,'status':'PASS'})
        except Exception as exc:
            report['checks'].append({'name':name,'status':'FAIL','reason':str(exc)})
    if args.render and all(row['status']=='PASS' for row in report['checks']):
        from qgis.core import Qgis, QgsMapSettings, QgsMapRendererParallelJob, QgsRectangle, QgsNetworkAccessManager, QgsNetworkRequestParameters, QgsNetworkReplyContent
        from qgis.PyQt.QtCore import QSize, QUrl
        from qgis.PyQt.QtGui import QColor
        project.clear(); project.setCrs(QgsCoordinateReferenceSystem('EPSG:3857'))
        layer = raster(ESRI, presenter.ESRI_LAYER, 23); presenter.restore_basemaps(project)
        x = -8.528708*20037508.342789244/180
        y = math.log(math.tan((90+33.223969)*math.pi/360))*20037508.342789244/math.pi
        settings = QgsMapSettings(); settings.setLayers([layer]); settings.setDestinationCrs(project.crs())
        settings.setFlag(Qgis.MapSettingsFlag.RenderBlocking, True)
        settings.setOutputSize(QSize(960,720)); settings.setExtent(QgsRectangle(x-60,y-45,x+60,y+45)); settings.setBackgroundColor(QColor('white'))
        render = QgsMapRendererParallelJob(settings); started = time.perf_counter(); render.start(); deadline = time.monotonic()+45
        while render.isActive() and time.monotonic()<deadline: app.processEvents(); time.sleep(.02)
        if render.isActive(): render.cancel(); raise TimeoutError('ESRI_NATIVE_RENDER_EXCEEDED_45_SECONDS')
        app.processEvents(); image = render.renderedImage(); png = args.output/'Plan_Esri_z18_overzoom.png'; assert image.save(str(png))
        # The raster provider consumes the reply before its forwarded finished
        # signal. Read the same downloaded bytes from this test's HTTP cache.
        for response in responses:
            if response['bytes']: continue
            cached = manager.cache().data(QUrl(response['url']))
            if cached is None: continue
            content = bytes(cached.readAll()); cached.close()
            response.update(bytes=len(content), sha256=hashlib.sha256(content).hexdigest(), jpeg=content.startswith(b'\xff\xd8\xff'), payload_evidence='ISOLATED_HTTP_CACHE_AFTER_NATIVE_REQUEST')
        colors = [image.pixelColor(a,b).rgb() for a in range(0,image.width(),4) for b in range(0,image.height(),4)]
        unique = len(set(colors)); white_fraction = sum(c == QColor('white').rgb() for c in colors)/len(colors)
        zooms = sorted({int(url.split('/tile/')[1].split('/')[0]) for url in requested})
        report['render'] = {'png':str(png.resolve()), 'extent_3857':list(settings.extent().toRectF().getCoords()), 'map_units_per_pixel':settings.mapUnitsPerPixel(), 'provider_zmax':zoom(layer), 'actual_request_zooms':zooms, 'request_urls':requested, 'responses':responses, 'unique_sample_colors':unique, 'white_fraction':white_fraction, 'seconds':time.perf_counter()-started, 'renderer_errors':[e.message for e in render.errors()]}
        assert zooms == [18], report['render']
        assert unique > 150 and white_fraction < .1, report['render']
        assert responses and all(r['status']==200 and r['jpeg'] and r['bytes']>5000 and r['sha256']!='9eafd300d61393184a4abc1d458564cfd1cd9b6f9c4e9c74687045c0a0e5b858' for r in responses), report['render']
        assert not render.errors(), report['render']
        report['render']['status'] = 'PASS'
    report['status'] = 'PASS' if all(row['status']=='PASS' for row in report['checks']) else 'FAIL'
    (args.output/'native-check.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), 'utf8')
    print(json.dumps(report, ensure_ascii=False), flush=True)
    project.clear(); gc.collect(); app.exitQgis()
    return 0 if report['status']=='PASS' else 1


if __name__ == '__main__':
    raise SystemExit(main())
