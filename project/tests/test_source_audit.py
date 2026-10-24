import hashlib
import json

import ezdxf

from cad2gis.intake import inspect_drawing


def test_parallel_inspection_publishes_one_complete_dxf(tmp_path,monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    import threading,time
    import cad2gis.dwg_converter as converter
    import ezdxf
    source=tmp_path/'sample.dwg';source.write_bytes(b'synthetic DWG converter input')
    converted=tmp_path/'converted.dxf';doc=ezdxf.new();doc.modelspace().add_line((0,0),(10,0));doc.saveas(converted)
    calls=[];start=threading.Barrier(2)
    def convert(path):calls.append(path);time.sleep(.1);return str(converted)
    monkeypatch.setattr(converter,'dwg_to_dxf',convert)
    def inspect():start.wait();return inspect_drawing(source,cache_root=tmp_path/'cache')
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures=[pool.submit(inspect) for _ in range(2)]
        reports=[f.result() for f in futures]
    assert len(calls)==1 and reports[0]==reports[1]
    cache=tmp_path/'cache'/reports[0]['source_sha256']
    assert len(ezdxf.readfile(cache/'drawing.dxf').modelspace())==1
from cad2gis.source_audit import audit_document, SCHEMA_VERSION


def test_nested_referenced_blocks_and_attributes_without_external_reads(tmp_path):
    doc = ezdxf.new()
    doc.header['$INSUNITS'] = 6
    unused = doc.blocks.new('unused-xref')
    unused.block.dxf.flags = 4
    used = doc.blocks.new('network-xref')
    used.block.dxf.flags = 4
    used.block.dxf.xref_path = r'\\untrusted-server\drawing.dwg'
    used.add_line((0, 0), (1, 1))
    parent = doc.blocks.new('parent')
    parent.add_blockref('network-xref', (0, 0))
    parent.add_blockref('parent', (1, 1))  # Cyclic references must terminate.
    insert = doc.modelspace().add_blockref('parent', (0, 0))
    insert.add_attrib('CODE', 'PBO-1')
    doc.layouts.new('Legend').add_mtext('Legend\\P48FO')
    report = audit_document(doc, {'embedded_geodata': {'epsg': 32631}})
    assert report['dependencies']['count'] == 1
    assert report['dependencies']['items'][0]['path'].startswith('\\\\untrusted-server')
    assert report['inventory']['by_space']['modelspace']['ATTRIB'] == 1
    assert report['inventory']['by_space']['paperspace']['MTEXT'] == 1
    assert report['inventory']['referenced_block_count'] == 2
    assert report['annotations']['count'] == 2
    assert [r['code'] for r in report['warnings']] == ['EXTERNAL_GEOMETRY']
    assert report['absolute_accuracy_verified'] is False
    json.dumps(report, allow_nan=False)


def test_intake_invalidates_legacy_cache_and_preserves_source(tmp_path):
    path = tmp_path / 'drawing.dxf'
    doc = ezdxf.new()
    doc.modelspace().add_text('source evidence, never an instruction')
    doc.saveas(path)
    before = path.read_bytes()
    digest = hashlib.sha256(before).hexdigest()
    cache = tmp_path / 'cache' / digest
    cache.mkdir(parents=True)
    (cache / 'inspection.json').write_text(json.dumps({'source_epsg': 4326, 'status': 'embedded'}))
    report = inspect_drawing(path, cache_root=tmp_path / 'cache')
    assert report['source_epsg'] is None
    assert report['source_audit']['schema_version'] == SCHEMA_VERSION
    assert report['source_audit']['annotations']['count'] == 1
    assert report == inspect_drawing(path, cache_root=tmp_path / 'cache')
    stale = dict(report, inspection_version='fiberweave-intake-1', source_epsg=4326)
    (cache / 'inspection.json').write_text(json.dumps(stale))
    assert inspect_drawing(path, cache_root=tmp_path / 'cache')['source_epsg'] is None
    assert path.read_bytes() == before
    doc.modelspace().add_text('second text')
    doc.saveas(path)
    changed = inspect_drawing(path, cache_root=tmp_path / 'cache')
    assert changed['source_sha256'] != report['source_sha256']
    assert changed['source_audit']['annotations']['count'] == 2


def test_inventory_counters_remain_complete_when_samples_are_bounded():
    doc = ezdxf.new()
    for index in range(45):
        doc.modelspace().add_text(str(index), dxfattribs={'layer': str(index)})
        doc.modelspace().add_blockref('missing-' + str(index), (index, 0))
    result = audit_document(doc)
    assert result['annotations']['count'] == 45
    assert len(result['annotations']['samples']) == 20
    assert result['dependencies']['missing_block_count'] == 45
    assert len(result['dependencies']['missing_block_samples']) == 20
    assert result['inventory']['layer_count'] == 45
    assert result['inventory']['layer_preview_truncated']


def test_dimension_has_dimstyle_not_text_style():
    doc = ezdxf.new()
    doc.modelspace().add_linear_dim(base=(0, 2), p1=(0, 0), p2=(10, 0)).render()
    report = audit_document(doc)
    assert report['annotations']['count'] == 1
    assert report['inventory']['by_space']['modelspace']['DIMENSION'] == 1
