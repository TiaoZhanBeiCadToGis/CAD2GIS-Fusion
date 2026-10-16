"""A genuinely changed proposal cannot erase rejection of an older value."""

from dataclasses import replace

import pytest
from shapely.affinity import translate

from cad2gis.design.checkpoint_storage import (
    checkpoint_from_record,
    checkpoint_to_record,
    read_checkpoint,
    write_checkpoint,
)
from cad2gis.design.staged_generation import (
    generate_effective_staged,
    with_stage_decisions,
)
from cad2gis.design.stages import StageContractError, StageDecision
from cad2gis.scene.models import fingerprint
from tests.design.test_staged_generation import request


@pytest.mark.parametrize("resupply_decision", [False, True])
def test_rejected_value_cannot_return_after_changed_round_and_checkpoint_restart(
    tmp_path, resupply_decision,
):
    initial = generate_effective_staged(request())
    run = next(x for x in initial.result.native_result.common_stage_runs
               if x.stage.value == "PBO_PLANNING")
    proposal = initial.nodes["pbo"].candidate_objects[0]
    decision = StageDecision(run.stage_run_id, proposal.candidate_id, "REJECT", "engineer",
                             "This exact placement cannot be built", request().generated_at)
    rejected = with_stage_decisions(initial, decisions=[decision])
    changed_request = request()
    premise = next(x.split(":", 1)[1] for x in proposal.source_objects if x.startswith("IMB:"))
    frame = changed_request.scenario.public_layers["IMB"]
    index = frame.index[frame.CODE == premise][0]
    frame.loc[index, "geometry"] = translate(frame.loc[index, "geometry"], xoff=15, yoff=15)
    changed = generate_effective_staged(changed_request, previous=rejected,
                                       changed_stages=["PBO_PLANNING"])
    assert decision in changed.superseded_decisions and decision not in changed.decisions
    new_proposal = next(x for x in changed.nodes["pbo"].candidate_objects
                        if x.candidate_id == proposal.candidate_id)
    assert new_proposal.proposed_geometry != proposal.proposed_geometry
    checkpoint_path = tmp_path / "changed.json"
    write_checkpoint(checkpoint_path, changed)
    reopened = read_checkpoint(checkpoint_path, expected_digest=changed.content_digest,
                               config_root=changed_request.config_root)
    with pytest.raises(StageContractError) as error:
        generate_effective_staged(request(), previous=reopened,
                                  changed_stages=["PBO_PLANNING"],
                                  decisions=[decision] if resupply_decision else None)
    assert error.value.code == "STAGED_REJECT_REQUIRES_INPUT_CHANGE"


@pytest.mark.parametrize("with_archived_rejection", [False, True])
def test_legacy_checkpoint_remains_readable_but_missing_rejected_values_refuse_reuse(
    with_archived_rejection,
):
    initial = generate_effective_staged(request())
    run = next(x for x in initial.result.native_result.common_stage_runs
               if x.stage.value == "PBO_PLANNING")
    proposal = initial.nodes["pbo"].candidate_objects[0]
    decision = StageDecision(run.stage_run_id, proposal.candidate_id, "REJECT", "engineer",
                             "Historical rejected placement", request().generated_at)
    legacy = replace(initial, superseded_decisions=(decision,) if with_archived_rejection else ())
    legacy = replace(legacy, content_digest=fingerprint(legacy.basis()))
    record = checkpoint_to_record(legacy)
    record["payload"]["fields"].pop("rejected_proposals", None)
    record["payload_digest"] = fingerprint(record["payload"])
    reopened = checkpoint_from_record(record, config_root=request().config_root)
    assert reopened.content_digest == legacy.content_digest
    assert with_stage_decisions(reopened, decisions=[]).superseded_decisions == reopened.superseded_decisions
    if with_archived_rejection:
        with pytest.raises(StageContractError) as error:
            generate_effective_staged(request(), previous=reopened)
        assert error.value.code == "STAGED_REJECT_PROPOSAL_HISTORY_REQUIRED"
    else:
        assert generate_effective_staged(request(), previous=reopened).executed_stages == ()
