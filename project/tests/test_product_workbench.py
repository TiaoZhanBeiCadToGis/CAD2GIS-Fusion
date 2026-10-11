import hashlib
import json
from types import SimpleNamespace

import pytest
from shapely.geometry import Point

from cad2gis.design_checker import DesignChecker, ValidationItem
from cad2gis.local_models import request_json
from cad2gis.models import GISFeature
from cad2gis.review_workbench import _json, evaluate_labels


def test_health_is_invariant_to_drawing_size_and_repeated_warnings():
    def score(n):
        checker = DesignChecker()
        features = [GISFeature(handle=str(i), layer="IMB", geometry=Point(i, 0),
                               feature_type="楼宇", standard_code="4101011") for i in range(n)]
        checker.items = [ValidationItem("4.30", "值域检查", "IMB", "WARNING", "domain", str(i))
                         for i in range(n // 2) for _ in range(3)]
        return checker._build_report({"IMB": features})
    assert score(10).score == score(100).score == 0.875
    assert score(10).score_breakdown["affected_objects"] == 5


def test_review_requires_bound_source_and_explicit_human_evidence():
    manifest = {"source_sha256": "abc", "samples": [{"id": "a", "stratum": "IMB"}]}
    manifest["manifest_sha256"] = hashlib.sha256(_json(manifest).encode()).hexdigest()
    labels = {"manifest_sha256": manifest["manifest_sha256"], "reviewer": "test reviewer",
              "labels": [{"id": "a", "verdict": "correct", "evidence": "checked source label"}]}
    result = evaluate_labels(manifest, labels)
    assert result["whole_drawing_accuracy"] is None
    assert result["strata"]["IMB"]["sample_conformance"] == 1
    assert result["strata"]["IMB"]["wilson95"][0] < 0.5
    labels["labels"][0]["evidence"] = ""
    with pytest.raises(ValueError, match="证据"):
        evaluate_labels(manifest, labels)
    manifest["source_sha256"] = "tampered"
    with pytest.raises(ValueError, match="变化"):
        evaluate_labels(manifest, labels)


def test_offline_endpoint_cannot_silently_send_cad_to_cloud():
    with pytest.raises(ValueError, match="本机"):
        request_json("/api/chat", {}, endpoint="https://example.com")


def test_intake_does_not_invent_epsg_from_coordinates(tmp_path, monkeypatch):
    import ezdxf

    from cad2gis import config
    from cad2gis.intake import inspect_drawing

    monkeypatch.setattr(config, "PROJECT_ROOT", tmp_path)
    doc = ezdxf.new()
    doc.modelspace().add_point((123456, 2345678))
    path = tmp_path / "unknown.dxf"
    doc.saveas(path)
    result = inspect_drawing(path)
    assert result["source_epsg"] is None
    assert result["status"] == "unknown"


def test_review_map_keeps_raw_evidence_and_aligns_geodata_source():
    from shapely.geometry import mapping

    from cad2gis.review_workbench import map_payload
    # Source local (0, 0) has a declared translation to Web Mercator origin.
    ctx = SimpleNamespace(source_epsg=3857, target_epsg=3857,
        stats={"geodata_transform": {"applied": True, "matrix": [1, 0, 0, 1, 111319.490793, 0]}})
    output = {"id": "o", "frame": "output", "geometry": mapping(Point(111319.490793, 0))}
    source = {"id": "s", "frame": "source", "geometry": mapping(Point(0, 0))}
    result = map_payload(ctx, [output], [source])
    assert result["geographic"]
    assert result["geometries"]["s"]["coordinates"][0] == pytest.approx(1)
    assert result["geometries"]["s"] == result["geometries"]["o"]
    assert source["geometry"]["coordinates"] == (0, 0)


def test_review_map_never_infers_crs_from_plausible_lon_lat():
    from cad2gis.review_workbench import map_payload
    record = {"id": "x", "frame": "output", "geometry": {"type": "Point", "coordinates": [120, 30]}}
    result = map_payload(SimpleNamespace(source_epsg=None, target_epsg=None, stats={}), [record], [])
    assert not result["geographic"] and result["geometries"]["x"] is None


def test_mapping_suggestions_keep_source_binding_and_separate_review_sampling(tmp_path):
    from cad2gis.context import PipelineContext
    from cad2gis.models import CADPrimitive
    from cad2gis.review_workbench import build_workbench
    path = tmp_path / 'fixture.dxf'
    path.write_text('test source identity', encoding='utf-8')
    obj = CADPrimitive(handle='X1', entity_type='POINT', layer='vendor_17', geometry=Point(1, 2))
    ctx = PipelineContext(input_path=str(path), primitives=[obj], cleaned_primitives=[obj])
    ctx.review_features = [GISFeature(handle='X1', feature_type='candidate', standard_code='4101000',
                                     layer='SEMANTIC_CANDIDATE', geometry=Point(500, 600))]
    ctx.stats['llm_candidates'] = [{'handle': 'X1', 'signature': 'sig', 'status': 'PENDING_HUMAN_REVIEW',
        'scope': 'source_semantics', 'proposal': {'role': 'BOITE', 'reason': 'Check legend'},
        'evidence_card': {'evidence': [{'id': 'legend/0', 'value': 'source quote'}]}}]
    page = build_workbench(ctx, tmp_path / 'out')
    suggestions = json.loads((page.parent / 'mapping_suggestions.json').read_text(encoding='utf-8'))
    assert suggestions['source_sha256'] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert suggestions['groups'][0]['handles'] == ['X1']
    assert suggestions['automatic_rule_installation'] is False
    manifest = json.loads((page.parent / 'review_manifest.json').read_text(encoding='utf-8'))
    assert all(not item['id'].startswith('model:') for item in manifest['samples'])
    assert 'model:X1' in page.read_text(encoding='utf-8')
    assert '"layer": "vendor_17", "geometry": {"type": "Point", "coordinates": [1.0, 2.0]}, "frame": "source"' in page.read_text(encoding='utf-8')


def test_ablation_records_regressions_and_additions_without_calling_them_accuracy():
    from scripts.compare_llm_runs import compare_snapshots
    a = {'BOITE': {'crs': 'None', 'records': {'a': {'geometry': 'p1', 'fields': {'CODE': 'SOURCE'}}}}}
    b = {'BOITE': {'crs': 'None', 'records': {'a': {'geometry': 'p2', 'fields': {'CODE': 'OTHER'}},
        'b': {'geometry': 'p3', 'fields': {}}}}}
    delta = compare_snapshots(a, b)['BOITE']
    assert delta['added'] == ['b']
    assert delta['fields_changed'] == {'a': ['CODE']}
    assert delta['geometry_changed'] == ['a']
    assert 'accuracy' not in delta
