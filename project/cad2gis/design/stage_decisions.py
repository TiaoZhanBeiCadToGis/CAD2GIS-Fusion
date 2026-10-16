"""Explicit stage choices projected through the existing native review model."""

import json
from collections.abc import Mapping
from dataclasses import replace

from cad2gis.scene.models import fingerprint

from .engineering_workspace import EngineeringWorkspaceError
from .models import Scenario
from .qgis_adapter import QgisReviewRequest
from .review import ReviewService
from .staged_generation import _proposal_values, _recompute_plan
from .stages import (
    DEFAULT_STAGE_DEPENDENCIES,
    AssistedDesignStage,
    StageContractError,
    StageDecision,
    _descendants,
)


def _information_scope(checkpoint, decision, candidates, stage=None):
    native = checkpoint.result.native_result
    runs = (*native.common_stage_runs, *(run for option in native.options for run in option.stage_runs))
    origins = {run.stage for run in runs if run.stage_run_id == decision.stage_run_id}
    try:
        origin = AssistedDesignStage(stage) if stage is not None else next(iter(origins)) if len(origins) == 1 else None
    except ValueError as exc:
        raise EngineeringWorkspaceError("REGENERATION_STAGE_DECISION_INVALID") from exc
    if origin is None:
        raise EngineeringWorkspaceError("REGENERATION_STAGE_INFORMATION_REFERENCE_CHANGED")
    downstream = _descendants(DEFAULT_STAGE_DEPENDENCIES, {origin}) - {origin}
    blocked = {candidate for run in runs if run.stage in downstream for candidate in run.candidate_ids if candidate in candidates}
    return origin.value, [stage.value for stage in AssistedDesignStage if stage in downstream], blocked


def _information(decision, contexts):
    context = contexts.get(fingerprint(decision.to_record()))
    if (
        not isinstance(context, Mapping)
        or set(context) != {"missing_information", "responsible_role"}
        or not isinstance(context["missing_information"], (list, tuple))
        or not context["missing_information"]
        or not all(isinstance(x, str) and x.strip() for x in context["missing_information"])
        or not isinstance(context["responsible_role"], str)
        or not context["responsible_role"].strip()
    ):
        raise EngineeringWorkspaceError("REGENERATION_STAGE_INFORMATION_CONTEXT_REQUIRED")
    return {
        "missing_information": list(context["missing_information"]),
        "responsible_role": context["responsible_role"],
    }


def project_stage_decisions(checkpoint, options, *, contexts):
    """Return detached native options; a stage ACCEPT never grants approval."""
    checkpoint.verify()
    if not isinstance(contexts, Mapping):
        raise EngineeringWorkspaceError("REGENERATION_STAGE_CONTEXT_INVALID")
    try:
        _recompute_plan(checkpoint.result.native_result, (), checkpoint.decisions)
    except StageContractError as exc:
        raise EngineeringWorkspaceError("REGENERATION_STAGE_DECISION_INVALID") from exc
    latest = {}
    for decision in checkpoint.decisions:
        latest[(decision.stage_run_id, decision.candidate_id)] = decision
    choices = {}
    information = {}
    for (_, candidate), decision in latest.items():
        if candidate in choices:
            raise EngineeringWorkspaceError("REGENERATION_STAGE_REFERENCE_AMBIGUOUS")
        choices[candidate] = decision
        if decision.decision.value == "NEEDS_INFORMATION":
            information[candidate] = _information(decision, contexts)
    needed = {
        fingerprint(x.to_record()) for x in choices.values()
        if x.decision.value == "NEEDS_INFORMATION"
    }
    if set(contexts) != needed:
        raise EngineeringWorkspaceError("REGENERATION_STAGE_CONTEXT_INVALID")
    matched = set()
    projected = []
    for option in options:
        scenario = Scenario.from_record(option.scenario.to_record())
        candidates = {x.candidate_id: x for x in (
            *scenario.candidate_objects, *scenario.candidate_relations
        )}
        local = {key: value for key, value in choices.items() if key in candidates}
        matched.update(local)
        locks = scenario.metadata.setdefault("staged_manual_locks", {})
        for candidate, decision in local.items():
            if decision.decision.value == "LOCK":
                locks[candidate] = {
                    "actor": decision.actor, "reason": decision.reason,
                    "stage_run_id": decision.stage_run_id,
                    "value_digest": fingerprint(candidates[candidate].to_record()),
                    "decision_digest": fingerprint(decision.to_record()),
                    "decided_at": decision.decided_at.isoformat(),
                }
        if not locks:
            scenario.metadata.pop("staged_manual_locks", None)
        service = ReviewService([scenario])
        records = {}
        for candidate, decision in sorted(local.items(), key=lambda x: (
            x[1].decided_at, x[1].stage_run_id, x[0]
        )):
            current = service.scenario(scenario.scenario_id)
            extra = information.get(candidate, {
                "missing_information": [], "responsible_role": None,
            })
            blocked = []
            scope = {}
            if decision.decision.value in {"REJECT", "NEEDS_INFORMATION"}:
                affected, _, _ = service._impact(current, current, candidate)
                if decision.decision.value == "NEEDS_INFORMATION":
                    stage, downstream, stage_candidates = _information_scope(checkpoint, decision, candidates)
                    blocked = sorted({candidate, *affected, *stage_candidates})
                    scope = {"stage": stage, "blocked_stages": downstream}
                service.apply(QgisReviewRequest(
                    current.scenario_id, candidate, decision.decision.value,
                    decision.actor, decision.reason, current.input_version,
                    current.rule_version, **extra,
                ), expected_revision=service.revision(current.scenario_id))
            records[candidate] = {
                "decision": decision.to_record(), **extra, **scope,
                "blocked_candidate_ids": blocked,
                "proposal_digest": fingerprint(candidates[candidate].to_record()),
                "proposal_values": sorted(_proposal_values([candidates[candidate].to_record()])),
            }
        scenario = service.scenario(scenario.scenario_id)
        if records:
            scenario.metadata["staged_review_choices"] = records
        projected.append(replace(option, scenario=scenario))
    if matched != set(choices):
        raise EngineeringWorkspaceError("REGENERATION_STAGE_REFERENCE_UNSUPPORTED")
    return tuple(projected)


def _choice_values(choice):
    values = choice.get("proposal_values")
    if not isinstance(values, list) or not values or any(
        not isinstance(x, str) or len(x) != 64
        or any(c not in "0123456789abcdefABCDEF" for c in x) for x in values
    ):
        raise EngineeringWorkspaceError("REGENERATION_STAGE_PROPOSAL_HISTORY_REQUIRED")
    return set(values)


def _archive_choice(scenario, choice):
    entry = {"choice": json.loads(json.dumps(choice)), "reason": "PROPOSAL_CHANGED_REVIEW_REQUIRED"}
    archived = scenario.metadata.setdefault("superseded_staged_review_choices", [])
    if entry not in archived:
        archived.append(entry)


def inherit_stage_decisions(parent, checkpoint, options):
    """A new executable cache does not erase the reviewed parent's choices."""
    reviewed = {x.scenario_id: x for x in parent.scenarios}
    generated = {x.candidate_package.option_key: x for x in options}
    history = {fingerprint(x.to_record()) for x in (
        *checkpoint.decisions, *checkpoint.superseded_decisions
    )}
    for original in parent.workspace.options:
        old_scene = reviewed[original.scenario.scenario_id]
        old_choices = old_scene.metadata.get("staged_review_choices", {})
        if not isinstance(old_choices, Mapping):
            raise EngineeringWorkspaceError("REGENERATION_STAGE_DECISION_INVALID")
        old_choices = json.loads(json.dumps(old_choices))
        option = generated.get(original.option_key)
        if option is None:
            if any(x.get("decision", {}).get("decision") == "NEEDS_INFORMATION" for x in old_choices.values()):
                raise EngineeringWorkspaceError("REGENERATION_STAGE_INFORMATION_REFERENCE_CHANGED")
            continue
        scenario = option.scenario
        candidates = {x.candidate_id: x for x in (
            *scenario.candidate_objects, *scenario.candidate_relations
        )}
        archived = old_scene.metadata.get("superseded_staged_review_choices", [])
        if not isinstance(archived, list):
            raise EngineeringWorkspaceError("REGENERATION_STAGE_DECISION_INVALID")
        for item in archived:
            try:
                choice = item["choice"]
                prior = StageDecision.from_record(choice["decision"])
            except (KeyError, TypeError, ValueError) as exc:
                raise EngineeringWorkspaceError("REGENERATION_STAGE_DECISION_INVALID") from exc
            _archive_choice(scenario, choice)
            if prior.decision.value == "REJECT" and prior.candidate_id in candidates:
                values = _proposal_values([candidates[prior.candidate_id].to_record()])
                if _choice_values(choice) & values:
                    existing = old_choices.get(prior.candidate_id)
                    if existing is not None and existing != choice:
                        raise EngineeringWorkspaceError("REGENERATION_STAGE_REFERENCE_AMBIGUOUS")
                    old_choices[prior.candidate_id] = choice
        records = json.loads(json.dumps(scenario.metadata.get("staged_review_choices", {})))
        service = ReviewService([scenario])
        for candidate, old in old_choices.items():
            try:
                prior = StageDecision.from_record(old["decision"])
                if not isinstance(old["proposal_digest"], str):
                    raise TypeError("proposal origin missing")
            except (KeyError, TypeError, ValueError) as exc:
                raise EngineeringWorkspaceError("REGENERATION_STAGE_DECISION_INVALID") from exc
            incoming = records.get(candidate)
            present = candidate in candidates
            unchanged = present and (
                bool(_choice_values(old) & _proposal_values([candidates[candidate].to_record()]))
                if prior.decision.value == "REJECT"
                else fingerprint(candidates[candidate].to_record()) == old["proposal_digest"]
            )
            if incoming:
                current = StageDecision.from_record(incoming["decision"])
                if current.to_record() == prior.to_record():
                    if prior.decision.value == "REJECT" and not unchanged:
                        raise EngineeringWorkspaceError("REGENERATION_STAGE_CONTEXT_CHANGED")
                    if any(incoming.get(key) != old.get(key) for key in (
                        "missing_information", "responsible_role"
                    )):
                        raise EngineeringWorkspaceError("REGENERATION_STAGE_CONTEXT_CHANGED")
                    continue
                if prior.decision.value == "REJECT" and unchanged:
                    raise EngineeringWorkspaceError("STAGE_DECISION_TRANSITION_INVALID")
                if prior.decision.value == "REJECT":
                    _archive_choice(scenario, old)
                if (
                    prior.decision.value == "NEEDS_INFORMATION"
                    and current.decision.value != "NEEDS_INFORMATION"
                    and fingerprint(prior.to_record()) not in history
                ):
                    raise EngineeringWorkspaceError("REGENERATION_STAGE_RESOLUTION_HISTORY_REQUIRED")
                continue
            if not present or not unchanged and prior.decision.value != "NEEDS_INFORMATION":
                if prior.decision.value == "NEEDS_INFORMATION":
                    raise EngineeringWorkspaceError("REGENERATION_STAGE_INFORMATION_REFERENCE_CHANGED")
                _archive_choice(scenario, old)
                continue
            copied = json.loads(json.dumps(old))
            if prior.decision.value in {"REJECT", "NEEDS_INFORMATION"}:
                current = service.scenario(scenario.scenario_id)
                if prior.decision.value == "NEEDS_INFORMATION":
                    affected, _, _ = service._impact(current, current, candidate)
                    stage, downstream, stage_candidates = _information_scope(checkpoint, prior, candidates, old.get("stage"))
                    copied.update(stage=stage, blocked_stages=downstream,
                                  blocked_candidate_ids=sorted({candidate, *affected, *stage_candidates}))
                service.apply(QgisReviewRequest(
                    current.scenario_id, candidate, prior.decision.value, prior.actor,
                    prior.reason, current.input_version, current.rule_version,
                    missing_information=copied["missing_information"],
                    responsible_role=copied["responsible_role"],
                ), expected_revision=service.revision(current.scenario_id))
            records[candidate] = copied
        # Apply reviewed candidate copies without losing independently stored audit.
        updated = service.scenario(scenario.scenario_id)
        scenario.candidate_objects = updated.candidate_objects
        scenario.candidate_relations = updated.candidate_relations
        if records:
            scenario.metadata["staged_review_choices"] = records
    return options
