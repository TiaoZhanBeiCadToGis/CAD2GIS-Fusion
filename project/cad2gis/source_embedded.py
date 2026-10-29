"""Read-only OLE recovery from native DWG bytes and MS-CFB streams.

No Office application, macros, external links, or embedded program is executed.
Object placement is an explicit footprint, never a claim of CAD vector recovery.
"""
import hashlib
import io
import json
import math
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import zipfile
from xml.etree import ElementTree

CFB_MAGIC = bytes.fromhex('d0cf11e0a1b11ae1')


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _native_placement(data, limitations):
    # AutoCAD's retained OLE wrapper has four 3D source corners, followed by
    # a sized CFB at offset 128. Validate the complete envelope before using
    # coordinates; do not infer positions from an arbitrary signature search.
    if len(data) < 128 or data[:2] not in (b'\x80\x55', b'\x81\x55') or data[128:136] != CFB_MAGIC:
        return None
    if struct.unpack_from('<I', data, 124)[0] != len(data)-128:
        limitations.append('NATIVE_OLE_FRAME_LENGTH_MISMATCH')
        return None
    xyz = struct.unpack_from('<12d', data, 2)
    points = [list(xyz[i:i+3]) for i in range(0, 12, 3)]
    if not all(math.isfinite(v) for v in xyz):
        limitations.append('NONFINITE_NATIVE_OLE_PLACEMENT'); return None
    from shapely.geometry import Polygon
    polygon = Polygon([p[:2] for p in points])
    if not polygon.is_valid or polygon.area <= 0 or max(p[2] for p in points)-min(p[2] for p in points) > 1e-8:
        limitations.append('DEGENERATE_OR_NONPLANAR_NATIVE_OLE_PLACEMENT'); return None
    return points


def _wmf_placeable(data):
    """Add a rendering wrapper using recorded WMF WindowOrg/WindowExt only."""
    if data[:4] != b'\x01\0\x09\0':
        return data, None
    pos, origin, extent = 18, (0, 0), None
    while pos + 6 <= len(data):
        size, fn = struct.unpack_from('<IH', data, pos)
        if size < 3 or pos + size*2 > len(data):
            raise ValueError('MALFORMED_WMF_RECORD')
        if fn in (0x020b, 0x020c) and size >= 5:
            y, x = struct.unpack_from('<hh', data, pos+6)
            if fn == 0x020b: origin = x, y
            elif extent is None: extent = x, y
        if fn == 0: break
        pos += size*2
    if extent is None or not extent[0] or not extent[1]:
        raise ValueError('WMF_SOURCE_WINDOW_EXTENT_UNAVAILABLE')
    x, y = origin; right, bottom = x+extent[0], y+extent[1]
    header = struct.pack('<IHhhhhHI', 0x9ac6cdd7, 0, x, y, right, bottom, 1440, 0)
    checksum = 0
    for value in struct.unpack('<10H', header): checksum ^= value
    return header + struct.pack('<H', checksum) + data, (origin, extent)


def recover_ole_payload(data, directory):
    """Extract original assets and supported structured content; retain all streams."""
    directory = Path(directory); directory.mkdir(parents=True, exist_ok=True)
    result = dict(payload_sha256=_sha(data), payload_byte_count=len(data),
        source_assets=[], limitations=[], placement_corners=None, cad_vector_recovered=False,
        content_status='NO_EMBEDDED_PAYLOAD' if not data else 'BINARY_PAYLOAD_PRESERVED',
        cells=[], text=[], native_streams=[])
    if not data: return result
    assets, limitations = result['source_assets'], result['limitations']
    def asset(name, raw, kind, **extra):
        (directory/name).write_bytes(raw)
        item = dict(path=name, kind=kind, sha256=_sha(raw), byte_count=len(raw), **extra)
        assets.append(item); return item
    asset('native-payload.bin', data, 'NATIVE_OLE_PAYLOAD')
    result['placement_corners'] = _native_placement(data, limitations)
    offset = data.find(CFB_MAGIC)
    if offset < 0:
        limitations.append('NO_COMPOUND_FILE_SIGNATURE'); return result
    cfb = data[offset:]; result['compound_offset'] = offset
    asset('compound.ole', cfb, 'OLE_COMPOUND_FILE')
    try:
        import olefile
    except ImportError:
        limitations.append('OLEFILE_DEPENDENCY_UNAVAILABLE'); return result
    supported = False
    def bitmap(raw, name, provenance):
        nonlocal supported
        from PIL import Image
        with Image.open(io.BytesIO(raw)) as image:
            image.load()
            asset(name, raw, 'EMBEDDED_BITMAP', source_stream=provenance,
                  pixel_size=list(image.size), image_format=image.format)
            png = io.BytesIO(); image.save(png, format='PNG')
            asset(name+'.png', png.getvalue(), 'RASTER_PREVIEW', source_stream=provenance,
                  pixel_size=list(image.size), preview_method='DECODED_SOURCE_BITMAP')
        supported = True
    try:
        with olefile.OleFileIO(io.BytesIO(cfb)) as compound:
            for i, path in enumerate(compound.listdir()):
                raw = compound.openstream(path).read(); name = '/'.join(path)
                result['native_streams'].append(dict(name=name, byte_count=len(raw), sha256=_sha(raw)))
                asset(f'stream-{i}.bin', raw, 'CFB_STREAM', source_stream=name)
                try:
                    if path[-1] == 'CONTENTS' and raw.startswith((b'BM', b'\x89PNG', b'\xff\xd8')):
                        bitmap(raw, f'image-{i}.bmp' if raw[:2] == b'BM' else f'image-{i}.png', name)
                    elif path[-1] == '\x01Ole10Native' and raw[4:6] == b'BM':
                        size = struct.unpack_from('<I', raw, 6)[0]
                        if size > len(raw)-4: raise ValueError('TRUNCATED_OLE_NATIVE_BITMAP')
                        bitmap(raw[4:4+size], f'image-{i}.bmp', name)
                    elif path[-1] == 'Package' and raw.startswith(b'PK'):
                        with zipfile.ZipFile(io.BytesIO(raw)) as package:
                            if sum(f.file_size for f in package.infolist()) > 64*1024*1024:
                                raise ValueError('EMBEDDED_PACKAGE_UNPACK_LIMIT')
                            names = package.namelist()
                            if 'xl/workbook.xml' in names:
                                asset('workbook.xlsx', raw, 'EMBEDDED_WORKBOOK', source_stream=name)
                                _workbook_content(raw, result)
                                supported = True
                            elif 'word/document.xml' in names:
                                asset('document.docx', raw, 'EMBEDDED_DOCUMENT', source_stream=name)
                                root = ElementTree.fromstring(package.read('word/document.xml'))
                                ns = {'w': 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}
                                result['text'].extend(''.join(p.itertext()) for p in root.findall('.//w:p', ns)
                                    if ''.join(p.itertext()).strip())
                                supported = True
                            for j, member in enumerate(names):
                                if member.startswith(('word/media/', 'xl/media/')):
                                    media = package.read(member)
                                    extension = Path(member).suffix.lower()
                                    asset(f'media-{i}-{j}'+extension, media, 'DOCUMENT_MEDIA', package_member=member)
                    elif path[-1].startswith('\x02OlePres'):
                        _presentation(raw, i, asset, limitations)
                except Exception as error:
                    limitations.append('STREAM_DECODE_'+name+':'+type(error).__name__+':'+str(error))
    except Exception as error:
        limitations.append('COMPOUND_DECODE:'+type(error).__name__+':'+str(error))
    if supported: result['content_status'] = 'SUPPORTED_CONTENT_EXTRACTED'
    result['preview_recovered'] = any(a['kind'] == 'RASTER_PREVIEW' for a in assets)
    result['cell_count'] = len(result['cells'])
    result['text_count'] = len(result['text'])
    if result['cells'] or result['text']:
        asset('structured-content.json', json.dumps(dict(cells=result['cells'], text=result['text']),
            ensure_ascii=False, indent=2).encode('utf8'), 'SEARCHABLE_DOCUMENT_CONTENT')
    return result


def _workbook_content(raw, result):
    import openpyxl
    formula = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=False, keep_links=False)
    cached = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True, keep_links=False)
    try:
        result['worksheets'] = formula.sheetnames
        visited = 0
        for sheet in formula:
            for row, values in zip(sheet.iter_rows(), cached[sheet.title].iter_rows()):
                for cell, value in zip(row, values):
                    visited += 1
                    if visited > 2_000_000: raise ValueError('WORKBOOK_CELL_SCAN_LIMIT')
                    if cell.value is None: continue
                    def scalar(v):
                        return v if v is None or isinstance(v, (bool, int, float, str)) else str(v)
                    result['cells'].append(dict(sheet=sheet.title, coordinate=cell.coordinate,
                        value=scalar(cell.value), cached_value=scalar(value.value), data_type=cell.data_type))
    finally:
        formula.close(); cached.close()


def _presentation(raw, index, asset, limitations):
    # MS-OLEDS 2.3.4: registered clipboard id, minimal TargetDevice, then
    # aspect/index/advf/reserved/width/height/size. Other layouts stay raw.
    if len(raw) < 40 or raw[:4] != b'\xff'*4 or struct.unpack_from('<I', raw, 8)[0] != 4:
        limitations.append('UNSUPPORTED_OLE_PRESENTATION_HEADER'); return
    width, height, size = struct.unpack_from('<III', raw, 28)
    if 40+size > len(raw): raise ValueError('TRUNCATED_OLE_PRESENTATION')
    picture = raw[40:40+size]
    extension = '.wmf' if picture[:4] == b'\x01\0\x09\0' else '.emf'
    asset(f'presentation-{index}'+extension, picture, 'OLE_PRESENTATION_GRAPHIC',
          clipboard_format=struct.unpack_from('<I', raw, 4)[0], source_extent=[width, height])
    try:
        from PIL import Image
        rendered, window = _wmf_placeable(picture)
        with Image.open(io.BytesIO(rendered)) as image:
            # Bound only the preview resolution; original bytes above stay exact.
            dpi = min(1440, max(72, int(1440*2048/max(abs(v) for v in window[1])))) if window else 96
            image.load(dpi=dpi)
            target = io.BytesIO(); image.save(target, format='PNG')
            asset(f'presentation-{index}.png', target.getvalue(), 'RASTER_PREVIEW',
                  pixel_size=list(image.size), preview_method='SOURCE_METAFILE_RENDER',
                  source_window=window, platform=os.name)
    except Exception as error:
        limitations.append('METAFILE_PREVIEW_UNAVAILABLE:'+type(error).__name__+':'+str(error))


def discover_dwgread():
    explicit = os.environ.get('FIBERWEAVE_DWGREAD')
    if explicit: return Path(explicit) if Path(explicit).is_file() else None
    found = shutil.which('dwgread') or shutil.which('dwgread.exe')
    if found: return Path(found)
    roots = [Path(os.environ.get('LOCALAPPDATA', str(Path.home()/'AppData/Local')))]
    # Desktop app's package cache can be outside its inherited LOCALAPPDATA.
    packages = Path.home()/'AppData/Local/Packages'
    if packages.is_dir():
        roots.extend(p/'LocalCache/Local' for p in packages.glob('OpenAI.Codex_*'))
    for root in roots:
        for candidate in sorted((root/'cad2gis/runtime').glob('libredwg-*/dwgread.exe'), reverse=True):
            if candidate.is_file(): return candidate
    return None


def native_ole_payloads(source_path, handles):
    """Use an available native reader; never install software or mutate the DWG."""
    from .source_replay import file_hash
    source_path = Path(source_path)
    receipt = dict(source_sha256=file_hash(source_path), backend='LIBREDWG_DWGREAD_JSON', status='UNAVAILABLE')
    executable = discover_dwgread()
    if executable is None: return {}, dict(receipt, reason='NATIVE_DWG_READER_UNAVAILABLE')
    receipt['reader_sha256'] = file_hash(executable)
    with tempfile.TemporaryDirectory(prefix='fiberweave-ole-') as temp:
        path = Path(temp)/'native.json'
        try:
            with path.open('wb') as output:
                process = subprocess.run([str(executable), '-O', 'JSON', str(source_path.resolve())],
                    stdout=output, stderr=subprocess.PIPE, timeout=180,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            receipt.update(exit_code=process.returncode, diagnostics_sha256=_sha(process.stderr),
                           native_json_sha256=file_hash(path))
            if process.returncode != 0: return {}, dict(receipt, reason='NATIVE_DWG_READER_FAILED')
            data = json.loads(path.read_bytes())
            output = {}
            for row in data.get('OBJECTS', []):
                if row.get('entity') != 'OLE2FRAME': continue
                handle = format(int(row['handle'][-1]), 'X')
                if handle in handles:
                    if handle in output: raise ValueError('DUPLICATE_NATIVE_OLE_HANDLE')
                    output[handle] = bytes.fromhex(row.get('data', ''))
            if file_hash(source_path) != receipt['source_sha256']:
                raise ValueError('SOURCE_CHANGED_DURING_NATIVE_OLE_RECOVERY')
            return output, dict(receipt, status='READ', recovered_handle_count=len(output))
        except Exception as error:
            return {}, dict(receipt, reason=type(error).__name__+':'+str(error))


def bind_embedded_objects(doc, source_path, index, directory):
    from shapely.affinity import affine_transform
    from shapely.geometry import Polygon, mapping
    records = [r for r in index['records'] if r['type'] == 'OLE2FRAME']
    if not records: return
    handles = {r['handle'] for r in records}
    payloads = {h: doc.entitydb[h].binary_data() for h in handles}
    missing = {h for h, payload in payloads.items() if not payload}
    if missing and Path(source_path).suffix.lower() == '.dwg':
        native, receipt = native_ole_payloads(source_path, missing)
        index['native_ole_receipt'] = receipt; payloads.update(native)
    recovered = {}
    for handle, payload in payloads.items():
        prefix = Path('embedded')/handle
        item = recover_ole_payload(payload, Path(directory)/prefix)
        item['payload_source'] = 'DXF_BINARY_DATA' if doc.entitydb[handle].binary_data() else 'ORIGINAL_DWG_NATIVE_READER'
        for asset in item['source_assets']: asset['path'] = (prefix/asset['path']).as_posix()
        recovered[handle] = item
    index['embedded_assets'] = [a for item in recovered.values() for a in item['source_assets']]
    for record in records:
        item = recovered[record['handle']]
        record['embedded_content'] = item
        record['source_assets'] = item['source_assets']
        record['geometry_decode'] = dict(decoder='native_ole_content_v1',
            representation='OLE_CONTENT_WITH_PLACEMENT_FOOTPRINT_NOT_CAD_VECTOR',
            content_status=item['content_status'], payload_source=item['payload_source'],
            cad_vector_recovered=False, preview_recovered=item.get('preview_recovered', False))
        record['geometry_limitations'] = ['OLE_CONTENT_IS_DOCUMENT_OR_RASTER_NOT_CAD_VECTOR'] + item['limitations']
        if item['placement_corners']:
            geometry = Polygon([p[:2] for p in item['placement_corners']])
            record['geometry'] = mapping(geometry); record['bounds'] = list(geometry.bounds)
            record['geometry_decode']['placement_provenance'] = 'NATIVE_OLE_WRAPPER_FOUR_CORNERS'
            if not record.get('wcs_error'):
                record['geometry_wcs'] = mapping(affine_transform(geometry, record['world_transform_2d']))
        if item['content_status'] == 'NO_EMBEDDED_PAYLOAD':
            record['geometry_limitations'].append('NO_EMBEDDED_PAYLOAD_RECOVERED')
