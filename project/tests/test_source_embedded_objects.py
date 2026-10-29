import io
import struct
import hashlib

import pytest
from PIL import Image


def bitmap_compound_file():
    """Minimal MS-CFB v3 fixture, one regular stream (no mini-FAT)."""
    image = Image.new('RGB', (64, 32), (20, 90, 180))
    target = io.BytesIO(); image.save(target, format='BMP'); bitmap = target.getvalue()
    count = (len(bitmap) + 511) // 512
    end, free = 0xfffffffe, 0xffffffff
    header = bytearray(512); header[:8] = bytes.fromhex('d0cf11e0a1b11ae1')
    struct.pack_into('<HHHHH', header, 24, 0x3e, 3, 0xfffe, 9, 6)
    struct.pack_into('<IIIIIIIII', header, 40, 0, 1, 0, 0, 4096, end, 0, end, 0)
    struct.pack_into('<109I', header, 76, 1, *([free] * 108))
    directory = bytearray(512)
    def entry(offset, name, kind, child, first, size):
        raw = (name + '\0').encode('utf-16le'); directory[offset:offset+len(raw)] = raw
        struct.pack_into('<HBBIII', directory, offset+64, len(raw), kind, 1, free, free, child)
        struct.pack_into('<IQ', directory, offset+116, first, size)
    entry(0, 'Root Entry', 5, 1, end, 0)
    entry(128, 'CONTENTS', 2, free, 2, len(bitmap))
    fat = [end, 0xfffffffd, *list(range(3, count+2)), end]
    fat += [free] * (128-len(fat))
    cfb = bytes(header) + bytes(directory) + struct.pack('<128I', *fat) + bitmap.ljust(count*512, b'\0')
    frame = bytearray(128); struct.pack_into('<H12d', frame, 0, 0x5580,
        10, 30, 0, 50, 30, 0, 50, 10, 0, 10, 10, 0)
    struct.pack_into('<I', frame, 124, len(cfb))
    return bytes(frame) + cfb, bitmap


def test_native_ole_bitmap_is_extracted_losslessly_and_preview_decoded(tmp_path):
    from cad2gis.source_embedded import recover_ole_payload
    payload, bitmap = bitmap_compound_file()
    result = recover_ole_payload(payload, tmp_path)
    assert result['content_status'] == 'SUPPORTED_CONTENT_EXTRACTED'
    assert result['placement_corners'] == [[10.,30.,0.],[50.,30.,0.],[50.,10.,0.],[10.,10.,0.]]
    asset = next(a for a in result['source_assets'] if a['kind'] == 'EMBEDDED_BITMAP')
    assert (tmp_path/asset['path']).read_bytes() == bitmap
    assert asset['sha256'] == hashlib.sha256(bitmap).hexdigest()
    preview = next(a for a in result['source_assets'] if a['kind'] == 'RASTER_PREVIEW')
    with Image.open(tmp_path/preview['path']) as image:
        assert image.size == (64, 32)
        assert image.getpixel((0, 0))[:3] == (20, 90, 180)
    assert result['cad_vector_recovered'] is False


def test_empty_ole_frame_is_not_reported_as_restored_content(tmp_path):
    from cad2gis.source_embedded import recover_ole_payload
    result = recover_ole_payload(b'', tmp_path)
    assert result['content_status'] == 'NO_EMBEDDED_PAYLOAD'
    assert not result['source_assets']


def test_native_ole_truncated_size_cannot_supply_source_placement(tmp_path):
    from cad2gis.source_embedded import recover_ole_payload
    payload, _ = bitmap_compound_file()
    result = recover_ole_payload(payload[:-50], tmp_path)
    assert result['placement_corners'] is None
    assert 'NATIVE_OLE_FRAME_LENGTH_MISMATCH' in result['limitations']


def test_native_ole_unknown_wrapper_does_not_guess_a_placement(tmp_path):
    from cad2gis.source_embedded import recover_ole_payload
    payload, _ = bitmap_compound_file()
    result = recover_ole_payload(b'XX' + payload[2:], tmp_path)
    assert result['placement_corners'] is None
    assert result['content_status'] == 'SUPPORTED_CONTENT_EXTRACTED'


def test_nested_ole_occurrences_share_assets_but_keep_distinct_world_placements(tmp_path):
    import ezdxf
    from ezdxf.lldxf.tags import Tags
    from ezdxf.lldxf.types import DXFTag
    from shapely.geometry import shape
    from cad2gis.source_replay import build_index
    from cad2gis.source_embedded import bind_embedded_objects
    payload, _ = bitmap_compound_file()
    doc = ezdxf.new(); block = doc.blocks.new('OLE_BLOCK', base_point=(10,10))
    entity = block.new_entity('OLE2FRAME', {})
    entity.acdb_ole2frame = Tags([DXFTag(100,'AcDbOle2Frame'),DXFTag(310,payload)])
    doc.modelspace().add_blockref('OLE_BLOCK',(100,200),dxfattribs={'rotation':90})
    doc.modelspace().add_blockref('OLE_BLOCK',(300,400),dxfattribs={'xscale':2})
    index = build_index(doc, source_sha256='synthetic', dxf_sha256='synthetic')
    bind_embedded_objects(doc, tmp_path/'drawing.dxf', index, tmp_path)
    records = [r for r in index['records'] if r['type']=='OLE2FRAME']
    assert len(records) == 2
    assert shape(records[0]['geometry_wcs']).bounds == pytest.approx((80,200,100,240))
    assert shape(records[1]['geometry_wcs']).bounds == pytest.approx((300,400,380,420))
    assert records[0]['source_assets'] == records[1]['source_assets']
    assert len(index['embedded_assets']) == len(records[0]['source_assets'])
    assert all(r['geometry_limitations'] == ['OLE_CONTENT_IS_DOCUMENT_OR_RASTER_NOT_CAD_VECTOR'] for r in records)


def test_bundle_rejects_modified_embedded_assets(tmp_path):
    import ezdxf
    from cad2gis.source_replay import write_bundle, load_bundle, file_hash
    source = tmp_path/'drawing.dxf'; ezdxf.new().saveas(source)
    folder = tmp_path/'bundle'
    index = write_bundle(source, source, folder)
    asset = folder/'embedded.bin'; asset.write_bytes(b'original')
    index['embedded_assets'] = [dict(path=asset.name, sha256=file_hash(asset))]
    import json
    index.pop('index_sha256')
    index['index_sha256'] = hashlib.sha256(json.dumps(index, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()).hexdigest()
    (folder/'source_index.json').write_text(json.dumps(index), encoding='utf8')
    asset.write_bytes(b'changed')
    with pytest.raises(ValueError, match='Embedded source asset'):
        load_bundle(folder, file_hash(source))
