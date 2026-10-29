"""Separate street context and source-frame hypotheses from formal geometry."""
from pathlib import Path
import json
import sqlite3
from shapely import from_wkb
from shapely.geometry import shape,box,mapping
from shapely.affinity import affine_transform
from shapely.ops import transform
from pyproj import Transformer


def write_location_maps(root,stats,source_hash):
    root=Path(root);area=stats.get('source_area_context') or {}
    if area.get('status')!='AREA_IDENTIFIED':return
    place=area['matches'][0];roi=box(*place['bbox_wgs84'])
    cfg=Path(__file__).resolve().parents[1]/'config/geography'
    streets=cfg/Path(place.get('street_reference','missing')).name
    if streets.is_file():
        data=json.loads(streets.read_text(encoding='utf8'))
        data['features']=[f for f in data['features'] if shape(f['geometry']).intersects(roi)]
        (root/'audit/location-streets.geojson').write_text(json.dumps(data,ensure_ascii=False),encoding='utf8')
    candidates=(stats.get('reference_grid_location') or {}).get('candidates') or []
    paths=list((root/'gpkg').glob('*.gpkg'))
    if not candidates or len(paths)!=1:return
    features=[]
    with sqlite3.connect(paths[0]) as db:
        for layer in ('CABLE','INFRASTRUCTURE'):
            column=db.execute('SELECT column_name FROM gpkg_geometry_columns WHERE table_name=?',(layer,)).fetchone()
            if not column:continue
            for h,blob in db.execute(f'SELECT HANDLE,"{column[0]}" FROM "{layer}"'):
                size={0:0,1:32,2:48,3:48,4:64}[(blob[3]>>1)&7]
                features.append((layer,h,from_wkb(blob[8+size:])))
    groups=[]
    # Identical 3/6-degree projection definitions may have separate EPSG codes.
    for candidate in candidates:
        same=next((g for g in groups if g['frame']==candidate['frame'] and
             all(abs(x-y)<1e-8 for x,y in zip(g['center_wgs84'],candidate['center_wgs84']))),None)
        if same:same['equivalent_epsgs'].append(candidate['candidate_epsg'])
        else:groups.append(dict(candidate,equivalent_epsgs=[candidate['candidate_epsg']]))
    files=[]
    for i,g in enumerate(groups):
        tx=Transformer.from_crs(g['candidate_epsg'],4326,always_xy=True)
        rows=[]
        for layer,h,geom in features:
            mapped=transform(tx.transform,affine_transform(geom,g['frame']['cad_to_reference_matrix']))
            rows.append(dict(type='Feature',geometry=mapping(mapped),properties=dict(
                source_handle=h,source_layer=layer,source_sha256=source_hash,
                role='SOURCE_FRAME_MAP_HYPOTHESIS',candidate_epsg=g['candidate_epsg'],
                datum_confirmed=False,formal_geometry_modified=False,
                frame_handle=g['frame']['handle'])))
        filename=f'location-grid-{i+1}.geojson'
        (root/'audit'/filename).write_text(json.dumps(dict(type='FeatureCollection',features=rows),ensure_ascii=False),encoding='utf8')
        files.append(dict(path=filename,**g))
    (root/'audit/location-map-versions.json').write_text(json.dumps(dict(
        source_sha256=source_hash,formal_source_epsg=None,versions=files),ensure_ascii=False,indent=2),encoding='utf8')
