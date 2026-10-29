import hashlib
import json
import ezdxf

from cad2gis import delivery_workflow


def test_nested_svg_digest_binds_saved_bytes_including_platform_newlines(tmp_path, monkeypatch):
    monkeypatch.setattr(ezdxf, 'readfile', lambda _: object())
    monkeypatch.setattr(delivery_workflow, '_nested_insert_svg',
                        lambda *_: '<svg xmlns="http://www.w3.org/2000/svg">\n<path d="M0 0L1 1"/>\n</svg>')
    index = {'source_sha256': 'ab'*32, 'records': [
        {'handle': '1', 'layout': 'Model', 'type': 'INSERT', 'block_name': 'NESTED'},
        {'handle': '3', 'layout': 'Model', 'type': 'LINE', 'insert_chain': ['1', '2']}]}
    catalog = delivery_workflow.write_symbol_catalog(tmp_path, index)
    entry = catalog['entries'][0]
    assert entry['render_method'] == 'EZDXF_INSERT_WITH_NESTED_TRANSFORMS'
    assert entry['nested_children_omitted'] == 0
    assert entry['source_sha256'] == index['source_sha256']
    saved = tmp_path/'audit/symbols'/entry['file']
    assert entry['svg_sha256'] == hashlib.sha256(saved.read_bytes()).hexdigest()


def test_review_geopackage_cannot_overwrite_business_delivery_link(tmp_path):
    for folder in ('gpkg','review'):
        (tmp_path/folder).mkdir()
        (tmp_path/folder/'example.gpkg').write_bytes(b'')
    workflow=delivery_workflow.write_workflow(tmp_path,{'source':{'name':'example','sha256':'ab'*32}})
    assert workflow['artifacts']['geopackage']=='gpkg/example.gpkg'
    assert workflow['artifacts']['review_geopackage']=='review/example.gpkg'


def test_review_binding_keeps_native_geodata_and_survives_qgis_repackaging(tmp_path):
    source_hash='cd'*32
    evidence=tmp_path/'audit/source_evidence'; evidence.mkdir(parents=True)
    index={'source_sha256':source_hash,'records':[]}
    (evidence/'source_index.json').write_text(json.dumps(index),encoding='utf8')
    manifest={'source':{'name':'local.dwg','sha256':source_hash},'crs':{'source_epsg':32648,'target_epsg':4326}}
    stats={'geodata_transform':{'applied':True,'matrix':[1,0,0,1,123,456]}}
    workflow=delivery_workflow.write_workflow(tmp_path,manifest,stats=stats,source_index=index)
    path=tmp_path/'audit/review-workspace/binding.json'
    binding=json.loads(path.read_text(encoding='utf8'))
    assert binding['source_index_sha256']==hashlib.sha256((evidence/'source_index.json').read_bytes()).hexdigest()
    assert binding['geodata_transform']==stats['geodata_transform']
    assert binding['crs']==manifest['crs']
    binding['registration']={'report_sha256':'immutable-derived-report'}
    path.write_text(json.dumps(binding),encoding='utf8')
    delivery_workflow.write_workflow(tmp_path,manifest,source_index=index)
    assert json.loads(path.read_text(encoding='utf8'))==binding
    assert workflow['artifacts']['review_binding']=='audit/review-workspace/binding.json'


def test_legacy_package_without_transform_evidence_does_not_guess_identity(tmp_path):
    index={'source_sha256':'cd'*32,'records':[]}
    evidence=tmp_path/'audit/source_evidence'; evidence.mkdir(parents=True)
    (evidence/'source_index.json').write_text(json.dumps(index),encoding='utf8')
    delivery_workflow.write_workflow(tmp_path,{'source':{'name':'old.dwg','sha256':'cd'*32}},source_index=index)
    assert not (tmp_path/'audit/review-workspace/binding.json').exists()
