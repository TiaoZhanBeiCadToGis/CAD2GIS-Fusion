"""Native regressions for displaced geometry/CRS and optional actual delivery."""
import gc
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import scripts.qgis_shared_homepass_preview
from qgis.core import QgsApplication,QgsGeometry,QgsPointXY,QgsCoordinateReferenceSystem,QgsVectorLayer
from scripts.qgis_eight_layer_design import make_memory,validate_layer


def check(records,delivery=None):
    package=json.loads(Path(records).read_text(encoding='utf-8'))
    accepted=[]
    for mutation in ('displaced_geometry','wrong_crs'):
        layer=make_memory(package,'SITE')
        if mutation=='displaced_geometry':
            f=next(layer.getFeatures());p=f.geometry().asPoint()
            layer.dataProvider().changeGeometryValues({f.id():QgsGeometry.fromPointXY(QgsPointXY(p.x()+1,p.y()+1))})
        else:layer.setCrs(QgsCoordinateReferenceSystem('EPSG:3857'))
        try:validate_layer(layer,package,'SITE')
        except ValueError:pass
        else:accepted.append(mutation)
    if accepted:raise AssertionError('NATIVE_GUARD_ACCEPTED_'+str(accepted))
    if delivery:
        root=Path(delivery)
        for name in package['layers']:
            for short,path in [(False,str(root/'design.gpkg')+'|layername='+name),(True,str(root/'Shape'/(name+'.shp')))]:
                layer=QgsVectorLayer(path,name,'ogr');validate_layer(layer,package,name,short=short)
    print('NATIVE_GEOMETRY_CRS_GUARDS_AND_DELIVERY_PASS',flush=True)


def run(records,delivery=None):
    app=QgsApplication([],False);app.initQgis()
    try:check(records,delivery)
    finally:gc.collect();app.exitQgis()


if __name__=='__main__':run(*sys.argv[1:])
