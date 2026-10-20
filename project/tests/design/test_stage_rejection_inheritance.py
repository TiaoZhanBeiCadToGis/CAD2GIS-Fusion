"""Native parent history uses physical proposal values across fresh caches."""

from types import SimpleNamespace

import pytest
from shapely.affinity import translate

from cad2gis.design.engineering_scoring import load_candidate_scoring_policy
from cad2gis.design.engineering_workspace import EngineeringWorkspaceError
from cad2gis.design.engineering_workspace_adapter import build_engineering_options
from cad2gis.design.stage_decisions import (
    inherit_stage_decisions,
    project_stage_decisions,
)
from cad2gis.design.staged_generation import (
    generate_effective_staged,
    with_stage_decisions,
)
from cad2gis.design.stages import StageDecision
from tests.design.test_engineering_workspace_review import POLICY_PATH
from tests.design.test_staged_generation import request


def _options(checkpoint):
    return build_engineering_options(checkpoint.result, load_candidate_scoring_policy(POLICY_PATH))


def _parent(options):
    return SimpleNamespace(scenarios=tuple(x.scenario for x in options),
        workspace=SimpleNamespace(options=tuple(SimpleNamespace(
            option_key=x.candidate_package.option_key, scenario=x.scenario) for x in options)))


def _rejected():
    checkpoint = generate_effective_staged(request())
    proposal = checkpoint.nodes["pbo"].candidate_objects[0]
    run = next(x for x in checkpoint.result.native_result.common_stage_runs
               if x.stage.value == "PBO_PLANNING")
    decision = StageDecision(run.stage_run_id, proposal.candidate_id, "REJECT", "owner",
                             "Original placement is rejected", request().generated_at)
    checkpoint = with_stage_decisions(checkpoint, decisions=[decision])
    return proposal, decision, project_stage_decisions(checkpoint, _options(checkpoint), contexts={})


def _assert_rejected(options, decision):
    for option in options:
        proposal = next(x for x in option.scenario.candidate_objects
                        if x.candidate_id == decision.candidate_id)
        assert proposal.design_status.value == "REJECTED"
        assert option.scenario.metadata["staged_review_choices"][decision.candidate_id]["decision"] == decision.to_record()


def test_fresh_native_inheritance_preserves_reject_when_only_audit_fields_change():
    _, decision, reviewed = _rejected()
    changed = request()
    changed.scenario.public_layers["IMB"]["AUDIT_NOTE"] = "Updated survey file note"
    fresh = generate_effective_staged(changed)
    inherited = inherit_stage_decisions(_parent(reviewed), fresh, _options(fresh))
    _assert_rejected(inherited, decision)


def test_fresh_native_inheritance_restores_rejection_of_a_returning_historical_value():
    proposal, decision, reviewed = _rejected()
    changed = request()
    premise = next(x.split(":", 1)[1] for x in proposal.source_objects if x.startswith("IMB:"))
    frame = changed.scenario.public_layers["IMB"]
    index = frame.index[frame.CODE == premise][0]
    frame.loc[index, "geometry"] = translate(frame.loc[index, "geometry"], xoff=0.00001, yoff=0.00001)
    second = generate_effective_staged(changed)
    inherited = inherit_stage_decisions(_parent(reviewed), second, _options(second))
    assert all(next(x for x in option.scenario.candidate_objects
                    if x.candidate_id == decision.candidate_id).design_status.value == "CANDIDATE"
               for option in inherited)
    third = generate_effective_staged(request())
    returned = inherit_stage_decisions(_parent(inherited), third, _options(third))
    _assert_rejected(returned, decision)


def test_legacy_native_reject_without_business_proof_cannot_be_silently_archived():
    _, decision, reviewed = _rejected()
    for option in reviewed:
        option.scenario.metadata["staged_review_choices"][decision.candidate_id].pop("proposal_values", None)
    changed = request()
    changed.scenario.public_layers["IMB"]["AUDIT_NOTE"] = "Changed audit provenance"
    fresh = generate_effective_staged(changed)
    with pytest.raises(EngineeringWorkspaceError) as error:
        inherit_stage_decisions(_parent(reviewed), fresh, _options(fresh))
    assert error.value.code == "REGENERATION_STAGE_PROPOSAL_HISTORY_REQUIRED"
