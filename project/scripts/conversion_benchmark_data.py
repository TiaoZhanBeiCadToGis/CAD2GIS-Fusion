"""Read unchanged method outputs with OGR; normalize CRS only for evaluation.

Native QGIS curved geometry is linearized by OGR for measurements and plots.
Raw method outputs remain the authoritative, unchanged artifacts.
"""
from pathlib import Path
import json, re, sys
from osgeo import ogr, osr
from shapely import wkb
from shapely.errors import GEOSException
from shapely.ops import transform
from shapely.affinity import affine_transform
from pyproj import Transformer
from functools import lru_cache

PROJECT=Path(__file__).resolve().parents[1]
BENCH=PROJECT/'data/temp/conversion-benchmark-20261023'
METHODS=['gdal','qgis_native','sky','studio','zero2','runker','mola','fiberweave']
ROLES={'SITE','BOITE','PTECH','IMB','CABLE','INFRASTRUCTURE','ZPM','ZNRO'}

@lru_cache(maxsize=2)
def local_grid_matrix(sample):
    if sample!='Morocco':return None
    sys.path.append(str(Path.home()/'AppData/Roaming/QGIS/QGIS3/profiles/default/python/plugins/fiberweave/engine/vendor'))
    import ezdxf
    doc=ezdxf.readfile(BENCH/'sources/Morocco.dxf')
    gd=doc.modelspace().get_geodata()
    if gd is None or gd.dxf.coordinate_type!=1:raise ValueError('Expected source local-grid GEODATA')
    nx,ny=tuple(gd.dxf.north_direction)[:2];scale=gd.dxf.horizontal_unit_scale
    norm=(nx*nx+ny*ny)**.5;nx/=norm;ny/=norm
    a,b,d,e=ny*scale,-nx*scale,nx*scale,ny*scale
    x,y=tuple(gd.dxf.design_point)[:2];X,Y=tuple(gd.dxf.reference_point)[:2]
    return [a,b,d,e,X-a*x-b*y,Y-d*x-e*y]

def inverse_matrix(m):
    a,b,d,e,x,y=m;det=a*e-b*d
    aa,bb,dd,ee=e/det,-b/det,-d/det,a/det
    return [aa,bb,dd,ee,-aa*x-bb*y,-dd*x-ee*y]

def paths_for(method,sample):
    if method=='qgis_native':return [BENCH/'sources'/f'{sample}.gpkg']
    if method=='fiberweave':return list((BENCH/method/sample/'gpkg').glob('*.gpkg'))
    if method=='mola':
        deliver=BENCH/method/sample/'run/delivery.gpkg'
        return [deliver] if deliver.exists() else []
    return list((BENCH/method/sample).glob('*.gpkg'))

def native_text(value):
    # Preserve meaningful Unicode, remove only DXF formatting control sequences.
    s=str(value or '')
    s=re.sub(r'\\[A-Za-z][^;{}]*;', '',s)
    return s.replace('\\P',' ').replace('{','').replace('}','').strip()

def own_handles(method,p):
    if method=='qgis_native':
        value=p.get('handle')
        return {format(int(value),'X')} if value is not None and int(value)>0 else set()
    keys={
        'fiberweave':['HANDLE','SOURCE_HANDLE','SOURCE_ROUTE_HANDLE','SOURCE_CABLE_HANDLE','SOURCE_CABLE_HANDLES'],
        'mola':['source_handle'], 'studio':['entity_handle','parent_handle'],
        'gdal':['EntityHandle'], 'zero2':['EntityHandle'], 'runker':['handle'], 'sky':['handle'],
    }[method]
    values=[]
    for key in keys:
        value=p.get(key)
        if isinstance(value,str) and value.startswith('['):
            try:value=json.loads(value)
            except ValueError:pass
        values.extend(value if isinstance(value,list) else [value])
    return {str(v).upper() for v in values if v is not None and re.fullmatch('[0-9a-fA-F]+',str(v))}

def read_output(method,sample):
    target=3857 if sample=='Indonesia' else 26192
    records=[];layers=[]
    for path in paths_for(method,sample):
        if not path.exists():continue
        ds=ogr.Open(str(path),0)
        if ds is None:raise RuntimeError(f'Cannot open {path}')
        for layer in ds:
            name=layer.GetName()
            if layer.GetGeomType()==ogr.wkbNone or name=='layer_styles':continue
            if method=='qgis_native' and name=='blocks':continue
            srs=layer.GetSpatialRef()
            if srs is None:raise RuntimeError(f'Unknown CRS: {path}:{name}')
            crs=srs.ExportToWkt(); projector=Transformer.from_crs(crs,target,always_xy=True)
            count=0;skipped=0
            for f in layer:
                p=f.items()
                if method=='qgis_native' and (p.get('block')!=-1 or p.get('space') not in (0,None)):
                    skipped+=1;continue
                if method in {'gdal','zero2'} and p.get('PaperSpace') not in (0,None):
                    skipped+=1;continue
                geom=f.GetGeometryRef()
                shape=None;world_shape=None;geometry_error=None
                if geom is not None and not geom.IsEmpty():
                    linear=geom.GetLinearGeometry()
                    linear.FlattenTo2D()
                    try:
                        shape=transform(projector.transform,wkb.loads(bytes(linear.ExportToWkb())))
                        world_shape=shape
                        # FW explicitly applies model-space GEODATA before projection.
                        # Bring it back to the source CAD frame for source geometry tests.
                        # Generic runs retained raw CAD coordinates; their strict CRS
                        # behavior is evaluated separately, without this normalization.
                        if sample=='Morocco' and method=='fiberweave':shape=affine_transform(shape,inverse_matrix(local_grid_matrix(sample)))
                    except GEOSException as exc:geometry_error=str(exc)
                cad_layer=next((str(p.get(key)) for key in ['SOURCE_LAYER','source_layer','cad_layer','Layer','layer'] if p.get(key) is not None),name)
                text=next((native_text(p.get(key)) for key in ['text','Text','text_value','plain_text','text_plain','TEXT_CONTENT','SOURCE_PREMISE_LABEL','display_label','DISPLAY_LABEL','CODE'] if p.get(key)), '')
                records.append(dict(method=method,sample=sample,table=name,role=name if name in ROLES else None,
                                    props=p,geometry=shape,world_geometry=world_shape,geometry_error=geometry_error,handles=own_handles(method,p),cad_layer=cad_layer,text=text))
                count+=1
            layers.append(dict(path=str(path),layer=name,model_features=count,excluded_nonmodel=skipped,source_crs=srs.GetAuthorityCode(None)))
        ds=None
    return records,layers

def dump(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
