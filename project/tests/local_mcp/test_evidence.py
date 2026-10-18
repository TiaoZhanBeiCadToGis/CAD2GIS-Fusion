import json
from pathlib import Path

import geopandas as gpd
import pytest
from shapely.geometry import Point

from cad2gis.mcp.contracts import ToolError
from cad2gis.mcp.storage import McpSettings, file_digest, register_artifacts


@pytest.fixture
def conversion(small_dxf, tmp_path):
    from cad2gis.mcp.operations import prepare_request, run_operation
    settings = McpSettings((tmp_path,), tmp_path / 'state')
    root = tmp_path / 'converted'
    run_operation('CONVERT', prepare_request(settings, 'CONVERT', dict(input_path=small_dxf)), root, lambda _: None)
    return root


def test_review_uses_verified_independent_snapshot(conversion, tmp_path):
    from cad2gis.mcp.operations import run_operation
    records = register_artifacts(conversion)
    before = {r['relative_path']: r['sha256'] for r in records}
    target = tmp_path / 'reviewed'
    request = dict(conversion_job_id='parent', source_output=str(conversion), source_artifacts=records,
                   review_profile_id='eight_layer')
    result = run_operation('REVIEW', request, target, lambda _: None)
    summary = result['summary']
    assert summary['decision_revision'] == 0
    assert summary['latest_decisions'] == {}
    assert summary['evaluations']
    assert {item['status'] for item in summary['evaluations']} <= {
        'PASS', 'FAIL', 'NOT_APPLICABLE', 'UNVERIFIABLE', 'ERROR'}
    for relative, digest in before.items():
        assert file_digest(conversion / relative) == digest == file_digest(target / relative)
        assert not (conversion / relative).samefile(target / relative)
    assert not (conversion / 'review').exists()


def test_snapshot_rejects_changed_registered_artifact(conversion, tmp_path):
    from cad2gis.mcp.evidence import snapshot_conversion
    records = register_artifacts(conversion)
    (conversion / 'conversion_manifest.json').write_text('{}')
    with pytest.raises(ToolError) as caught:
        snapshot_conversion(conversion, records, tmp_path / 'review')
    assert caught.value.code == 'ARTIFACT_CHANGED'


def test_review_rejects_configuration_change_before_execution(conversion, tmp_path):
    from cad2gis.mcp.operations import run_operation
    with pytest.raises(ToolError) as caught:
        run_operation('REVIEW', dict(source_output=str(conversion), source_artifacts=register_artifacts(conversion),
            configuration_sha256='changed'), tmp_path / 'review', lambda _: None)
    assert caught.value.code == 'CONFIGURATION_CHANGED'


def test_findings_page_filters_keep_native_fields(conversion, tmp_path):
    from cad2gis.mcp.evidence import review_findings, review_summary
    from cad2gis.mcp.operations import run_operation
    target = tmp_path / 'reviewed'
    result = run_operation('REVIEW', dict(source_output=str(conversion),
        source_artifacts=register_artifacts(conversion)), target, lambda _: None)
    findings = review_summary(target)['findings']
    assert result['summary']['finding_count'] == len(findings)
    assert findings
    first = review_findings(target, dict(offset=0, limit=1))
    assert first['items'] == findings[:1]
    assert first['total'] == len(findings)
    assert first['next_offset'] == (1 if len(findings) > 1 else None)
    matching = review_findings(target, dict(status=findings[0]['status'], rule_id=findings[0]['rule_id']))
    assert all(item['status'] == findings[0]['status'] and item['rule_id'] == findings[0]['rule_id']
               for item in matching['items'])


def test_feature_code_ambiguity_handle_and_stable_fid(tmp_path):
    from cad2gis.mcp.evidence import feature_evidence
    root = tmp_path / 'evidence'
    root.mkdir()
    gpkg = root / 'facts.gpkg'
    gpd.GeoDataFrame(dict(CODE=['same', 'same'], HANDLE=['H1', 'H2'],
                         geometry=[Point(0, 0), Point(1, 1)]), crs=3857).to_file(gpkg, layer='BOITE')
    (root / 'conversion_manifest.json').write_text(json.dumps(dict(artifacts=dict(geopackage='facts.gpkg'))))
    with pytest.raises(ToolError) as caught:
        feature_evidence(root, 'BOITE', dict(code='same'))
    assert caught.value.code == 'OBJECT_AMBIGUOUS'
    assert 'feature_id' in str(caught.value)
    by_handle = feature_evidence(root, 'BOITE', dict(handle='H2'))
    by_id = feature_evidence(root, 'BOITE', dict(feature_id=by_handle['feature_id']))
    assert by_id == by_handle
    assert by_handle['properties']['CODE'] == 'same'
    assert by_handle['properties']['HANDLE'] == 'H2'
    assert by_handle['artifact_sha256'] == file_digest(gpkg)
    with pytest.raises(ToolError) as caught:
        feature_evidence(root, 'BOITE', dict(code='missing'))
    assert caught.value.code == 'OBJECT_NOT_FOUND'
    with pytest.raises(ToolError) as caught:
        feature_evidence(root, 'SITE', dict(feature_id=1))
    assert caught.value.code == 'LAYER_NOT_FOUND'


def test_review_worker_summary_is_bounded_for_many_finding_ids(conversion, tmp_path, monkeypatch):
    from cad2gis.review.workspace import ReviewWorkspace
    from cad2gis.mcp.operations import run_operation
    original = ReviewWorkspace.summary

    def huge_summary(workspace, *args):
        summary = original(workspace, *args)
        summary['evaluations'][0]['finding_ids'] = [f'RF-{i:020d}' for i in range(40000)]
        return summary

    monkeypatch.setattr(ReviewWorkspace, 'summary', huge_summary)
    result = run_operation('REVIEW', dict(source_output=str(conversion),
        source_artifacts=register_artifacts(conversion)), tmp_path / 'reviewed', lambda _: None)
    assert len(json.dumps(result)) < 65536
    assert result['summary']['evaluations'][0]['finding_count'] == 40000
