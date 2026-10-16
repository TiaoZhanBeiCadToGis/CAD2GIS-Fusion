"""Read limits and immutable decision history at the staged native boundary."""

import os
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest

from cad2gis.design.engineering_scoring import load_candidate_scoring_policy
from cad2gis.design.engineering_workspace import EngineeringWorkspaceError
from cad2gis.design.stages import AssistedDesignStage, StageDecision
from tests.design.test_native_regeneration import (
    POLICY_PATH,
    setup_bridge,
)
from tests.design.test_native_regeneration import (
    api as bridge_api,
)
from tests.design.test_native_regeneration import (
    eja02_design as _fixture,
)
from tests.design.test_staged_generation import NOW, api, request

eja02_design = _fixture


def test_lineage_size_limit_is_enforced_on_bytes_despite_stale_stat(
    tmp_path, eja02_design, monkeypatch
):
    bridge = bridge_api()
    parent, source, checkpoint, exports = setup_bridge(tmp_path, eja02_design)
    preview = bridge.prepare_regeneration(
        checkpoint,
        parent,
        source,
        load_candidate_scoring_policy(POLICY_PATH),
        output_root=exports,
        output_name="regenerated",
        actor="designer",
        reason="bounded lineage loader",
    )
    child = bridge.persist_regeneration(
        preview, approved_digest=preview.content_digest, approved_by="designer"
    )
    path = child.path / "regeneration_lineage.json"
    stat = Path.stat

    def stale_stat(current, *args, **kwargs):
        actual = stat(current, *args, **kwargs)
        if current == path:
            values = list(actual)
            values[6] = 0
            return os.stat_result(values)
        return actual

    monkeypatch.setattr(Path, "stat", stale_stat)
    monkeypatch.setattr(bridge, "MAX_LINEAGE_BYTES", 64)
    with pytest.raises(EngineeringWorkspaceError):
        bridge.load_regeneration(child.path, expected_digest=preview.content_digest)


def test_duplicate_semantic_decision_preserves_original_audit_time():
    engine = api()
    initial = engine.generate_staged(request())
    run = next(
        x
        for x in initial.result.native_result.common_stage_runs
        if x.stage is AssistedDesignStage.PBO_PLANNING
    )
    lock = StageDecision(
        run.stage_run_id,
        run.candidate_ids[0],
        "LOCK",
        "designer",
        "preserve location",
        NOW,
    )
    locked = engine.generate_staged(request(), previous=initial, decisions=[lock])
    retimed = replace(lock, decided_at=NOW + timedelta(days=1))
    repeated = engine.generate_staged(request(), previous=locked, decisions=[retimed])
    assert repeated.decisions[0].decided_at == NOW
