"""Hash-bound CAD evidence, occurrence-aware lookup and original DXF rendering."""
from collections import Counter
import hashlib
import html
import json
from pathlib import Path
import re
import shutil

from shapely.geometry import mapping, Point, Polygon

SCHEMA = 'fiberweave-source-replay-1'


def file_hash(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def source_handles(properties):
    """Only explicit source fields; never guess a hex suffix from business IDs."""
    handles = set()
    for key in ('SOURCE_HANDLE', 'SOURCE_ROUTE_HANDLE', 'SOURCE_CABLE_HANDLE', 'SERVICE_AREA_SOURCE_HANDLE',
                'SERVICE_BOITE_SOURCE_HANDLE', 'CONNECTED_CABLE_HANDLE'):
        value = str(properties.get(key) or '').strip().upper()
        if re.fullmatch('[0-9A-F]+', value):
            handles.add(value)
    for key in ('SOURCE_CABLE_HANDLES', 'SOURCE_WALK_DEVICE_HANDLES'):
        value = properties.get(key)
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                value = []
        if isinstance(value, list):
            handles.update(str(v).upper() for v in value if re.fullmatch('[0-9a-fA-F]+', str(v)))
    value = str(properties.get('HANDLE') or '').strip().upper()
    if re.fullmatch('[0-9A-F]+', value):
        handles.add(value)
    return sorted(handles)


def entity_geometry(entity):
    """Detached source geometry for overlays; drawing rendering remains separate."""
    from .input_parser import _extract_line_entity, _extract_polygon_entity, _extract_face_entity
    kind = entity.dxftype()
    if kind in ('TEXT', 'MTEXT', 'ATTRIB', 'ATTDEF', 'INSERT'):
        point = entity.dxf.insert
        return Point(point.x, point.y)
    if kind == 'POINT':
        point = entity.dxf.location
        return Point(point.x, point.y)
    if kind in ('LINE', 'LWPOLYLINE', 'POLYLINE', 'ARC', 'CIRCLE', 'ELLIPSE', 'SPLINE'):
        geometry = _extract_line_entity(entity, '', False).geometry
        if geometry is not None and geometry.geom_type == 'LineString' and geometry.is_ring:
            return Polygon(geometry.coords)
        return geometry
    if kind in ('HATCH', 'REGION'):
        return _extract_polygon_entity(entity, '').geometry
    if kind in ('SOLID', 'TRACE', '3DFACE'):
        return _extract_face_entity(entity, '').geometry
    return None


def build_index(doc, *, source_sha256, dxf_sha256, source_crs=None):
    from ezdxf.math import Matrix44
    from shapely.affinity import affine_transform
    records, unresolved = [], []
    def visit(entity, space, chain=(), definitions=(), matrix=None, inherited_layer='0'):
        matrix = matrix if matrix is not None else Matrix44()
        handle = str(entity.dxf.get('handle', '')).upper()
        record = dict(handle=handle, layout=space, insert_chain=list(chain),
                      occurrence_id='/'.join((space, *chain, handle)),
                      type=entity.dxftype(), layer=entity.dxf.get('layer', '0'),
                      coordinate_frame='BLOCK_DEFINITION' if chain else 'LAYOUT_WCS')
        record['effective_layer'] = inherited_layer if record['layer'] == '0' else record['layer']
        record['color'] = entity.dxf.get('color', 256)
        record['linetype'] = entity.dxf.get('linetype', 'BYLAYER')
        try:
            from .source_geometry import decode_source_geometry
            geometry, decoded = decode_source_geometry(entity, entity_geometry)
            if decoded.get('components'):
                record['components'] = decoded.pop('components')
            record['geometry_decode'] = decoded
            if decoded.get('geometry_limitations'):
                record['geometry_limitations'] = decoded['geometry_limitations']
            if decoded.get('external_resource'):
                unresolved.append(dict(handle=handle, occurrence_id=record['occurrence_id'], **decoded['external_resource']))
            record['geometry'] = mapping(geometry) if geometry is not None and not geometry.is_empty else None
            record['bounds'] = list(geometry.bounds) if geometry is not None and not geometry.is_empty else None
            # Row-vector Matrix44 composition respects nested INSERT scale,
            # reflection, rotation, translation and block base points.
            origin = matrix.transform((0,0,0)); x = matrix.transform((1,0,0)); y = matrix.transform((0,1,0))
            record['world_transform_2d'] = [x.x-origin.x,y.x-origin.x,x.y-origin.y,y.y-origin.y,origin.x,origin.y]
            if abs(x.z-origin.z)>1e-8 or abs(y.z-origin.z)>1e-8:
                record['wcs_error'] = 'NON_PLANAR_BLOCK_REQUIRES_NATIVE_REVIEW'
            elif chain and geometry is not None and not geometry.is_empty:
                transformed = affine_transform(geometry, [x.x-origin.x,y.x-origin.x,x.y-origin.y,y.y-origin.y,origin.x,origin.y])
                record['geometry_wcs'] = mapping(transformed)
            for component in record.get('components', []):
                from shapely.geometry import shape
                if not record.get('wcs_error'):
                    component['geometry_wcs'] = mapping(affine_transform(shape(component['geometry']),
                        [x.x-origin.x,y.x-origin.x,x.y-origin.y,y.y-origin.y,origin.x,origin.y]))
        except Exception as error:
            record.update(geometry=None, bounds=None, geometry_error=type(error).__name__+': '+str(error))
        if entity.dxftype() in ('TEXT', 'MTEXT', 'ATTRIB', 'ATTDEF'):
            record['text'] = entity.plain_text() if entity.dxftype() == 'MTEXT' else entity.dxf.get('text', '')
        if entity.dxftype() == 'LWPOLYLINE':
            points=list(entity.get_points('xy'))
            record['closed_flag']=bool(entity.closed)
            record['first_last_coincident']=bool(len(points)>2 and points[0]==points[-1])
        if entity.dxftype() == 'INSERT':
            record['block_name'] = entity.dxf.name
            record['insert_transform'] = dict(insert=list(entity.dxf.insert), rotation=entity.dxf.rotation,
                xscale=entity.dxf.xscale, yscale=entity.dxf.yscale, zscale=entity.dxf.zscale)
        records.append(record)
        if entity.dxftype() != 'INSERT':
            return
        for attr in entity.attribs:
            visit(attr, space, chain, definitions, matrix, record['effective_layer'])
        name = entity.dxf.name
        block = doc.blocks.get(name)
        if block is None or name in definitions or len(definitions) >= 32:
            unresolved.append(dict(handle=handle, block=name, reason='MISSING_OR_CYCLIC_BLOCK'))
            return
        if block.block.dxf.flags & 12:
            unresolved.append(dict(handle=handle, block=name, reason='XREF_NOT_RESOLVED'))
            return
        for child in block:
            visit(child, space, (*chain, handle), (*definitions, name), entity.matrix44() @ matrix, record['effective_layer'])
    for layout in doc.layouts:
        for entity in layout:
            visit(entity, layout.name)
    result = dict(schema_version=SCHEMA, source_sha256=source_sha256, dxf_sha256=dxf_sha256,
                source_crs=source_crs, records=records, record_count=len(records),
                layout_counts=dict(Counter(r['layout'] for r in records)), unresolved=unresolved,
                limitations=['DXF replay is converted drawing evidence, not a field survey or original DWG screenshot.',
                            'Block definition coordinates require their recorded INSERT chain; paper coordinates are not GIS coordinates.',
                            'Unavailable XREF, fonts, proxy/OLE and image content must be reviewed in the original authoring application.'])
    result['index_sha256'] = hashlib.sha256(json.dumps(result,sort_keys=True,ensure_ascii=False,allow_nan=False).encode()).hexdigest()
    return result


def write_bundle(dxf_path, source_path, directory, *, source_crs=None, dimensions=None):
    import ezdxf
    directory = Path(directory); directory.mkdir(parents=True, exist_ok=True)
    source_hash = file_hash(source_path); dxf_hash = file_hash(dxf_path)
    doc = ezdxf.readfile(dxf_path)
    index = build_index(doc, source_sha256=source_hash,
                        dxf_sha256=dxf_hash, source_crs=source_crs)
    from .source_embedded import bind_embedded_objects
    bind_embedded_objects(doc, source_path, index, directory)
    # Ship the exact input bytes as well as the normalized DXF. A portable
    # delivery must not depend on a source path on its author's workstation.
    original = directory / ('original' + Path(source_path).suffix.lower())
    if Path(source_path).resolve() != original.resolve():
        shutil.copy2(source_path, original)
    if file_hash(original) != source_hash:
        raise ValueError('Original source changed while binding the delivery')
    index['original_file'] = original.name
    index['original_name'] = Path(source_path).name
    if dimensions is None:
        from .length_evidence import extract_dimensions
        dimensions = extract_dimensions(doc)
    (directory / 'dimensions.json').write_text(json.dumps(dimensions, ensure_ascii=False, allow_nan=False), encoding='utf-8')
    index['dimensions_sha256'] = file_hash(directory / 'dimensions.json')
    del index['index_sha256']
    index['index_sha256'] = hashlib.sha256(json.dumps(index,sort_keys=True,ensure_ascii=False,allow_nan=False).encode()).hexdigest()
    target = directory / 'source.dxf'
    if Path(dxf_path).resolve() != target.resolve():
        shutil.copy2(dxf_path, target)
    if file_hash(source_path) != source_hash or file_hash(target) != dxf_hash:
        raise ValueError('Source changed while creating evidence bundle')
    (directory / 'source_index.json').write_text(json.dumps(index, ensure_ascii=False, allow_nan=False), encoding='utf-8')
    return index


def load_bundle(directory, expected_source_sha256):
    directory = Path(directory)
    index = json.loads((directory / 'source_index.json').read_text(encoding='utf-8'))
    if index.get('schema_version') != SCHEMA or index.get('source_sha256') != expected_source_sha256:
        raise ValueError('Source evidence belongs to a different drawing')
    payload = {k:v for k,v in index.items() if k!='index_sha256'}
    if hashlib.sha256(json.dumps(payload,sort_keys=True,ensure_ascii=False,allow_nan=False).encode()).hexdigest()!=index.get('index_sha256'):
        raise ValueError('Source evidence index was modified')
    if file_hash(directory / 'source.dxf') != index.get('dxf_sha256'):
        raise ValueError('Source DXF evidence was modified')
    if index.get('original_file'):
        original = (directory / index['original_file']).resolve()
        if not original.is_relative_to(directory.resolve()) or file_hash(original) != expected_source_sha256:
            raise ValueError('Original source evidence was modified')
    if index.get('dimensions_sha256') and file_hash(directory / 'dimensions.json') != index['dimensions_sha256']:
        raise ValueError('Dimension evidence was modified')
    for asset in index.get('embedded_assets', []):
        path = (directory / asset['path']).resolve()
        if not path.is_relative_to(directory.resolve()) or not path.is_file() or file_hash(path) != asset['sha256']:
            raise ValueError('Embedded source asset was modified or escaped the evidence bundle')
    return index


def replay(directory, handles, *, expected_source_sha256, output_dir, layout_name='Model', margin=30):
    """Render original CAD entities and nearby context, with exact queried handles.

    Nested entities select their owning INSERT occurrence. Ambiguous layout and
    repeated occurrences remain explicit. No web, shell, fonts or XREF fetching.
    """
    import ezdxf
    from ezdxf import bbox
    from ezdxf.addons.drawing import Frontend, RenderContext, svg, layout, config
    from ezdxf.math import BoundingBox2d
    index = load_bundle(directory, expected_source_sha256)
    requested = {str(h).upper() for h in handles}
    if not requested or len(requested) > 100:
        raise ValueError('Request between 1 and 100 exact source HANDLEs')
    hits = [r for r in index['records'] if r['handle'] in requested and r['layout'] == layout_name]
    missing = sorted(requested - {r['handle'] for r in hits})
    if not hits:
        raise ValueError('No matching source HANDLE in the selected layout')
    doc = ezdxf.readfile(Path(directory) / 'source.dxf')
    top_handles = {r['insert_chain'][0] if r['insert_chain'] else r['handle'] for r in hits}
    selected = [doc.entitydb[h] for h in sorted(top_handles)]
    box = bbox.extents(selected, fast=True)
    if not box.has_data:
        raise ValueError('Selected CAD entities have no renderable extents')
    margin = float(margin)
    if not 0 <= margin <= 10000:
        raise ValueError('Margin must be 0..10000 source drawing units')
    width, height = max(box.size.x, 1), max(box.size.y, 1)
    pad = max(margin, max(width, height)*.05)
    bounds = [box.extmin.x-pad, box.extmin.y-pad, box.extmax.x+pad, box.extmax.y+pad]
    context = []
    for entity in doc.layouts.get(layout_name):
        try:
            ext = bbox.extents([entity], fast=True)
            if ext.has_data and ext.extmax.x >= bounds[0] and ext.extmin.x <= bounds[2] and ext.extmax.y >= bounds[1] and ext.extmin.y <= bounds[3]:
                context.append(entity)
        except Exception:
            continue
    backend = svg.SVGBackend()
    cfg = config.Configuration(background_policy=config.BackgroundPolicy.WHITE,
        image_policy=config.ImagePolicy.IGNORE, proxy_graphic_policy=config.ProxyGraphicPolicy.IGNORE)
    frontend = Frontend(RenderContext(doc), backend, config=cfg)
    frontend.draw_entities(context)
    render_box = BoundingBox2d([(bounds[0], bounds[1]), (bounds[2], bounds[3])])
    graphic = backend.get_string(layout.Page(260, 180), render_box=render_box)
    output = Path(output_dir); output.mkdir(parents=True, exist_ok=False)
    (output/'source.svg').write_text(graphic, encoding='utf-8')
    receipt = dict(schema_version=SCHEMA, source_sha256=expected_source_sha256, dxf_sha256=index['dxf_sha256'],
        layout=layout_name, requested_handles=sorted(requested), missing_handles=missing,
        occurrences=hits, context_entity_count=len(context), render_bounds=bounds,
        source_crs=index.get('source_crs'), engineering_approval=False,
        svg_sha256=file_hash(output/'source.svg'), limitations=index['limitations'])
    (output/'receipt.json').write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding='utf-8')
    body = html.escape(json.dumps(receipt, ensure_ascii=False, indent=2))
    (output/'replay.html').write_text('<!doctype html><meta charset="utf-8"><title>FiberWeave 原图证据回放</title>'
        '<style>body{font:15px system-ui;margin:24px;background:#f6f7f9;color:#172331}svg{width:100%;max-height:75vh;background:white}pre{white-space:pre-wrap}</style>'
        '<h1>原图证据回放</h1><p>来源：经哈希核验的 DXF。按 HANDLE 查询；图中包含邻近原图上下文。原图证据不代表实测。</p>'
        + graphic + '<details open><summary>来源、位置与限制</summary><pre>'+body+'</pre></details>', encoding='utf-8')
    return dict(receipt, html_path=str(output/'replay.html'), svg_path=str(output/'source.svg'))
