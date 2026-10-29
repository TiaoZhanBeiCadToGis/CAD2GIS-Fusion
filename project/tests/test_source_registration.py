import json
from shapely.geometry import Point
from pyproj import Transformer
from cad2gis.models import GISFeature
from cad2gis.source_registration import refine_declared_grid, load_bound_references, digest


def fixture():
    t = Transformer.from_crs(3857, 4326, always_xy=True)
    items, anchors = [], []
    for i, x in enumerate((1000, 1500)):
        items.append(GISFeature(handle=str(i), feature_type='PTECH', standard_code='4104011', geometry=Point(x, 2000), fixed_props={'CODE': f'P{i}'}))
        lon, lat = t.transform(x+30, 2040)
        anchors.append(dict(identifier=f'EXT.P{i}', longitude=lon, latitude=lat, source_sha256='a'*64))
    return items, anchors


def test_source_translation_is_derived_and_remains_unverified():
    items, anchors = fixture()
    report = refine_declared_grid(items, [1,0,0,1,0,0], 3857, anchors)
    assert report['applied'] and abs(report['shift_m']-50) < 1e-6
    assert report['absolute_accuracy_verified'] is False and report['independent_check_count'] == 0
    assert items[0].geometry.equals(Point(1000,2000))
    assert report['matches'][0]['match_rule'] == 'SOURCE_EXT_STATUS_PREFIX_ALIAS'


def test_inconsistent_reference_and_duplicate_asset_are_rejected():
    items, anchors = fixture()
    anchors[1]['longitude'] += .002
    assert not refine_declared_grid(items,[1,0,0,1,0,0],3857,anchors)['applied']
    items, anchors = fixture()
    anchors.append(dict(anchors[0], identifier='P0'))
    assert not refine_declared_grid(items,[1,0,0,1,0,0],3857,anchors)['applied']


def test_unmatched_cross_project_name_does_not_snap_to_nearest_pole():
    items, anchors = fixture()
    anchors.append(dict(anchors[0],identifier='EXT.OTHER.P0'))
    r = refine_declared_grid(items,[1,0,0,1,0,0],3857,anchors)
    assert r['applied'] and len(r['matches']) == 2 and len(r['rejected']) == 1


def test_reference_manifest_requires_both_original_and_dxf_hash(tmp_path):
    src=tmp_path/'a.dwg'; src.write_bytes(b'original')
    dxf=tmp_path/'a.dxf'; dxf.write_bytes(b'dxf')
    row=dict(source_path=src.name, source_sha256=digest(src), dxf_path=dxf.name, dxf_sha256=digest(dxf), project_group='one', anchors=[dict(source_sha256=digest(src))])
    (tmp_path/'coordinate_reference_index.json').write_text(json.dumps(dict(schema='fiberweave-coordinate-reference-index-1', drawings=[row])))
    assert len(load_bound_references(src,digest(src))['anchors']) == 1
    dxf.write_bytes(b'changed')
    assert load_bound_references(src,digest(src))['anchors'] == []
