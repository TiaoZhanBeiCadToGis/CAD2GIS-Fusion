"""Manual revisions keep project metres and immutable geographic source facts."""
from copy import deepcopy
import importlib.util
import json
from pathlib import Path

import pytest
from pyproj import Transformer
from shapely.affinity import translate
from shapely.geometry import mapping, shape
from shapely.ops import transform

from test_manual_surface_review import fixture_documents, edits, module, REFS

ROOT = Path(__file__).resolve().parents[2]


def _contract():
    spec = importlib.util.spec_from_file_location('generic_metric_surface_contract', ROOT/'project/cad2gis/design/multisource_surface_contract.py')
    result = importlib.util.module_from_spec(spec); spec.loader.exec_module(result)
    return result


def fixture():
    def move(value):
        if isinstance(value, dict):
            if value.get('type') in {'Point','LineString','Polygon','MultiPolygon','MultiLineString'}:
                return mapping(translate(shape(value), 500000., 9000000.))
            return {k: ('EPSG:32748' if k == 'crs' and v == 'EPSG:32629' else move(v)) for k,v in value.items()}
        if isinstance(value, list): return [move(v) for v in value]
        return value
    surface, admission = fixture_documents()
    surface, admission, edit = move(surface), move(admission), move(edits())
    for doc in edit.values(): doc['crs']['properties']['name'] = 'EPSG:32748'
    surface['metric_crs'] = 'EPSG:32748'
    surface['analysis_crs'] = 'EPSG:32748'
    to_geo = Transformer.from_crs(32748,4326,always_xy=True).transform
    for asset in admission['fixed_assets']:
        asset['geometry'] = mapping(transform(to_geo, shape(asset['geometry'])))
        asset['crs'] = 'EPSG:4326'
    return surface, admission, edit


def record(surface):
    return dict(crs=surface['crs'], metric_crs='EPSG:32748', layers=dict(
        design_scope=surface['layers']['design_scope'],
        building_ownership_envelopes=surface['layers']['buildings'],
        roads_ground_research=surface['layers']['roads'],
        routing_surface_candidates=surface['layers']['routing_surface_candidates']))


@pytest.mark.parametrize('via_keyword', [False, True])
def test_surface_admission_uses_explicit_project_metres_and_retains_actual_source_crs(via_keyword):
    surface, admission, _ = fixture()
    value = record(surface)
    keyword = {'analysis_crs': value.pop('metric_crs')} if via_keyword else {}
    before = deepcopy((value, admission['fixed_assets']))
    result = _contract().build_surface_admission(value, project_id='SOUTHERN-PROJECT',
        fixed_assets=admission['fixed_assets'], accepted_research_assumptions=True, **keyword)
    assert result['status'] == 'ADMITTED_RESEARCH'
    assert result['crs'] == 'EPSG:32748'
    assert shape(result['layers']['buildings'][0]['geometry']).area == pytest.approx(16.,abs=1e-6)
    assert shape(result['layers']['routing_surface_candidates'][0]['geometry']).area == pytest.approx(384.,abs=1e-6)
    assert all(row['analysis_crs'] == 'EPSG:32748' for row in result['provenance'])
    assert result['fixed_asset_reviews'][0]['source_crs'] == 'EPSG:4326'
    assert result['fixed_asset_reviews'][0]['analysis_geometry']['coordinates'] == pytest.approx((500010.,9000012.),abs=1e-6)
    assert (value, admission['fixed_assets']) == before


@pytest.mark.parametrize('crs', ['EPSG:4326','EPSG:2263'])
def test_surface_admission_rejects_non_metric_analysis_frame(crs):
    surface, admission, _ = fixture()
    value = record(surface); value['metric_crs'] = crs
    with pytest.raises(ValueError, match='METRIC|ANALYSIS'):
        _contract().build_surface_admission(value, project_id='SOUTHERN-PROJECT', fixed_assets=admission['fixed_assets'],
            accepted_research_assumptions=True)


def test_manual_revision_and_snapshot_preserve_utm48s(tmp_path):
    surface, admission, edit = fixture()
    before = deepcopy((surface, admission))
    backend = module()
    result = backend.build_manual_revision(surface, admission, edit, project_id='SOUTHERN-PROJECT', source_refs=REFS)
    assert result['status'] == 'VALIDATED_REVISION_AWAITING_PREPARE', result['issues']
    assert result['admission']['crs'] == 'EPSG:32748'
    assert result['admission']['fixed_assets'] == admission['fixed_assets']
    assert result['design_surfaces']['crs'] == 'EPSG:32748'
    assert result['ledger']['partition_areas_m2']['full_scope'] == pytest.approx(400.)
    assert (surface, admission) == before
    source = tmp_path/'prepared'; source.mkdir()
    for name, value in [('design-surfaces.json', surface),('admission.json',admission)]:
        (source/name).write_text(json.dumps(value),'utf8')
    snapshot = backend.export_review_snapshot(source)
    assert snapshot['crs']['properties']['name'] == 'EPSG:32748'
    assert shape(snapshot['features'][0]['geometry']).area == pytest.approx(16.)


def test_utm48s_manual_cli_export_validate_apply_keeps_all_documents_in_same_frame(tmp_path):
    surface, admission, _ = fixture()
    source = tmp_path/'prepared'; source.mkdir()
    for name, value in [('design-surfaces.json', surface),('admission.json',admission)]:
        (source/name).write_text(json.dumps(value),'utf8')
    backend = module(); exported = tmp_path/'exported'
    request = dict(project_id='SOUTHERN-PROJECT',input_directory=str(source),output_directory=str(exported),
        metric_crs='EPSG:32748',analysis_crs='EPSG:32748',surface_edits_file=str(exported/'surfaces.geojson'),
        passage_edits_file=str(exported/'passages.geojson'))
    assert backend.apply_request(dict(request,action='EXPORT'))['status'] == 'EXPORTED'
    checked = backend.apply_request(dict(request,action='VALIDATE',output_directory=str(tmp_path/'revision')))
    assert checked['status'] == 'VALIDATED_REVISION_AWAITING_PREPARE', checked
    applied = backend.apply_request(dict(action='APPLY_VALIDATED',project_id='SOUTHERN-PROJECT',
        input_directory=str(source),manual_revision_directory=checked['manual_revision_directory'],
        output_directory=str(tmp_path/'applied'),metric_crs='EPSG:32748'))
    assert applied['status'] == 'APPLIED_VALIDATED_REVISION', applied
    for name in ('manual-passage-candidates.geojson','manual-blocked-passages.geojson'):
        assert json.loads((tmp_path/'applied'/name).read_text('utf8'))['crs']['properties']['name'] == 'EPSG:32748'


def test_manual_revision_rejects_edit_frame_mismatch():
    surface, admission, edit = fixture()
    edit['passages']['crs']['properties']['name'] = 'EPSG:32629'
    result = module().build_manual_revision(surface,admission,edit,project_id='SOUTHERN-PROJECT',source_refs=REFS)
    assert result['status'] == 'INVALID_REVISION'
    assert result['issues']


def test_manual_revision_returns_invalid_result_for_unusable_edit_crs():
    surface, admission, edit = fixture()
    edit['surfaces']['crs'] = 'not-a-crs'
    result = module().build_manual_revision(surface,admission,edit,project_id='SOUTHERN-PROJECT',source_refs=REFS)
    assert result['status'] == 'INVALID_REVISION'
    assert result['issues']
