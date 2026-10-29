"""Deliver source CAD independently of telecom eligibility, with full accounting."""
from collections import Counter, defaultdict
import json
from pathlib import Path

from shapely.geometry import shape


def write_source_cad_delivery(directory, index, primitives, annotations, business_features):
    import geopandas as gpd
    from .source_replay import source_handles
    directory = Path(directory); directory.mkdir(parents=True, exist_ok=True)
    roles = {str(p.handle): str((p.block_attrs or {}).get('layout_role') or 'PHYSICAL_CANDIDATE')
             for p in [*primitives, *annotations]}
    business = defaultdict(list)
    for f in business_features:
        for h in source_handles(dict(f.fixed_props or {}, HANDLE=f.handle)):
            business[h].append(f.handle)
    buckets, ledger = defaultdict(list), []
    for record in index['records']:
        occurrence = record['occurrence_id']
        root = (record.get('insert_chain') or [record['handle']])[0]
        geometry_json = record.get('geometry_wcs')
        if not record.get('insert_chain') and geometry_json is None and not record.get('wcs_error'):
            geometry_json = record.get('geometry')
        reason = record.get('wcs_error') or record.get('geometry_error')
        geometry = shape(geometry_json) if geometry_json else None
        if geometry is None or geometry.is_empty:
            status = 'UNSUPPORTED_GEOMETRY'
            reason = reason or 'NO_GEOMETRY_DECODER_FOR_'+record['type']
        elif geometry.geom_type not in ('Point','LineString','Polygon','MultiLineString','MultiPolygon','MultiPoint','GeometryCollection'):
            status = 'UNSUPPORTED_GEOMETRY'; reason = geometry.geom_type
        else:
            status = 'EXPORTED'
            components = record.get('components') or [dict(component_id='0', type=record['type'],
                geometry_wcs=geometry_json, text=record.get('text'))]
            for component in components:
                component_geometry = shape(component['geometry_wcs'])
                family = 'POINT' if component_geometry.geom_type.endswith('Point') else 'LINE' if component_geometry.geom_type.endswith('LineString') else 'POLYGON'
                buckets[family].append(dict(OCCURRENCE=occurrence, HANDLE=record['handle'], ROOT_HANDLE=root,
                LAYOUT=record['layout'], CAD_TYPE=record['type'], CAD_LAYER=record.get('effective_layer', record['layer']),
                COMPONENT_ID=component['component_id'], COMPONENT_TYPE=component['type'],
                BLOCK_NAME=record.get('block_name'), TEXT=component.get('text'),
                ROLE=roles.get(root, 'SOURCE_CONTEXT'), SOURCE_SHA256=index['source_sha256'],
                INSERT_CHAIN=json.dumps(record.get('insert_chain',[])),
                BUSINESS_HANDLES=json.dumps(business.get(root,[])), geometry=component_geometry))
        ledger.append(dict(occurrence_id=occurrence, handle=record['handle'], root_handle=root,
                           layout=record['layout'], type=record['type'], status=status, reason=reason,
                           geometry_limitations=record.get('geometry_limitations',[]),
                           geometry_decode=record.get('geometry_decode',{}),
                           component_count=len(record.get('components',[])),
                           embedded_content=record.get('embedded_content'),
                           source_assets=record.get('source_assets',[]),
                           partition_role=roles.get(root, 'SOURCE_CONTEXT'), business_handles=business.get(root,[])))
    gpkg = directory/'source-cad.gpkg'
    layers = {}
    for family, rows in buckets.items():
        name = 'CAD_'+family
        frame = gpd.GeoDataFrame(rows, geometry='geometry', crs=None)
        # Native drawing coordinates may include a GEODATA affine transform.
        # Assigning its projected EPSG here would falsely imply that transform
        # has already happened. The companion project intentionally stays local.
        frame.to_file(gpkg, layer=name, driver='GPKG', engine='pyogrio')
        layers[name] = len(rows)
    counts = Counter(r['status'] for r in ledger)
    partial = sum(bool(r['geometry_limitations']) for r in ledger)
    result = dict(schema_version='fiberweave-source-cad-delivery-1', source_sha256=index['source_sha256'],
        coordinate_frame='NATIVE_LAYOUT_WCS', crs_assignment=None, declared_source_crs=index.get('source_crs'),
        status='EXPORTED_WITH_UNSUPPORTED' if counts['UNSUPPORTED_GEOMETRY'] or index['unresolved'] or partial else 'ALL_RECORD_GEOMETRIES_EXPORTED',
        source_record_count=len(index['records']), accounted_record_count=len(ledger), exported_record_count=counts['EXPORTED'],
        exported_feature_count=sum(layers.values()),
        unsupported_record_count=counts['UNSUPPORTED_GEOMETRY'], partial_geometry_record_count=partial, layers=layers, unresolved_dependencies=index['unresolved'],
        records=ledger, limitations=['Curves are tessellated by the CAD parser; this is not lossless CAD serialization.',
            'Fonts, raster/underlay/proxy content and 3D block planes require native CAD review.',
            'Raw geometry conversion is distinct from telecom asset recognition.'])
    (directory/'source-accounting.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf8')
    return {k:v for k,v in result.items() if k!='records'}
