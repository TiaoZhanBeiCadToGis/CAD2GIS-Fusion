"""Approval provenance changes and actual algorithm input changes differ."""

import shutil
from dataclasses import replace
from datetime import timedelta

from shapely.affinity import translate

from tests.design.test_staged_generation import request


def api():
    from cad2gis.design import staged_generation

    assert hasattr(staged_generation, "generate_effective_staged"), (
        "effective business-input stage execution missing"
    )
    return staged_generation.generate_effective_staged


def test_audit_only_snapshot_change_reuses_upstream_real_payloads():
    generate = api()
    first = generate(request())
    later = replace(request(), generated_at=request().generated_at + timedelta(minutes=1))
    later = replace(later, scenario=replace(
        later.scenario, source_fingerprints={"WORKING_SNAPSHOT": "B" * 64},
        semantic_digest="C" * 64,
    ))
    second = generate(later, previous=first, changed_stages=["CARRIER_ROUTING"])
    assert second.executed_stages == ("CARRIER_ROUTING", "CABLE_CAPACITY", "FINAL_REVIEW")
    assert second.input_binding == first.input_binding
    assert second.result.native_result.common_stage_runs == first.result.native_result.common_stage_runs
    assert second.result.request.scenario.source_fingerprints == {"WORKING_SNAPSHOT": "B" * 64}
    assert second.content_digest != first.content_digest


def test_effective_geometry_change_invalidates_upstream_despite_partial_request():
    generate = api()
    first = generate(request())
    changed = request()
    frame = changed.scenario.public_layers["IMB"]
    frame.loc[0, "geometry"] = translate(frame.loc[0, "geometry"], xoff=10, yoff=10)
    second = generate(changed, previous=first, changed_stages=["CARRIER_ROUTING"])
    assert "INPUT_AUDIT" in second.executed_stages
    assert "DEMAND_NORMALIZATION" in second.executed_stages
    assert second.input_binding != first.input_binding
    assert second.result.public_digest != first.result.public_digest


def test_changed_registered_rule_forces_actual_upstream_regeneration(tmp_path):
    generate = api()
    config = tmp_path / "config"
    shutil.copytree(request().config_root, config)
    initial = replace(request(), config_root=config)
    first = generate(initial)
    path = config / "design/eja02_mvp.yaml"
    path.write_text(path.read_text(encoding="utf-8") + "\n# changed rule contents\n", encoding="utf-8")
    second = generate(initial, previous=first, changed_stages=["CARRIER_ROUTING"])
    assert "INPUT_AUDIT" in second.executed_stages
    assert second.rule_binding != first.rule_binding


def test_changed_producer_does_not_reuse_old_upstream_nodes(monkeypatch):
    generate = api()
    first = generate(request())
    monkeypatch.setattr("cad2gis.design.staged_generation.producer_binding", lambda: "F" * 64)
    second = generate(request(), previous=first, changed_stages=["CARRIER_ROUTING"])
    assert "INPUT_AUDIT" in second.executed_stages
    assert second.producer_digest == "F" * 64


def test_unchanged_input_noop_preserves_payload_but_refreshes_audit_time():
    generate = api()
    first = generate(request())
    later = replace(request(), generated_at=request().generated_at + timedelta(minutes=1))
    second = generate(later, previous=first)
    assert second.executed_stages == ()
    assert second.result.native_result.common_stage_runs == first.result.native_result.common_stage_runs
    assert second.result.request.generated_at == later.generated_at
