"""Candidate-granular impact planning for reviewed EJA02 options."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass

from .eja02_planner import Eja02AssistedDesignResult, Eja02DesignOption
from .stages import (
    StageContractError,
    StageDecision,
    StageDecisionKind,
    validate_decision_history,
)


@dataclass(frozen=True)
class Eja02LocalRecomputePlan:
    changed_premise_ids: tuple[str, ...]
    affected_bpe_ids: tuple[str, ...]
    invalidated_candidate_ids: tuple[str, ...]
    preserved_locked_candidate_ids: tuple[str, ...]
    suppressed_candidate_ids: tuple[str, ...]
    business_digest: str


def _digest(payload: dict[str, object]) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest().upper()


def plan_eja02_local_recompute(
    result: Eja02AssistedDesignResult,
    option: Eja02DesignOption,
    *,
    changed_premise_ids: Sequence[str],
    decisions: Sequence[StageDecision] = (),
    incompatible_locked_candidate_ids: Sequence[str] = (),
) -> Eja02LocalRecomputePlan:
    if option not in result.options:
        raise StageContractError("STAGE_OPTION_INVALID")
    changed = tuple(sorted({str(value).strip() for value in changed_premise_ids if str(value).strip()}))
    if not changed:
        raise StageContractError("STAGE_FIELD_INVALID", field="changed_premise_ids")

    all_runs = (*result.common_stage_runs, *option.stage_runs)
    run_by_id = {run.stage_run_id: run for run in all_runs}
    referenced_runs = []
    seen_runs: set[str] = set()
    for decision in decisions:
        run = run_by_id.get(decision.stage_run_id)
        if run is None:
            raise StageContractError("STAGE_RUN_MISSING", stage_run_id=decision.stage_run_id)
        if run.stage_run_id not in seen_runs:
            referenced_runs.append(run)
            seen_runs.add(run.stage_run_id)
    ordered = validate_decision_history(decisions, referenced_runs) if decisions else ()
    latest: dict[tuple[str, str], StageDecision] = {}
    for decision in ordered:
        latest[(decision.stage_run_id, decision.candidate_id)] = decision
    locked = {
        item.candidate_id for item in latest.values() if item.decision is StageDecisionKind.LOCK
    }
    suppressed = {
        item.candidate_id for item in latest.values() if item.decision is StageDecisionKind.REJECT
    }
    conflicts = sorted(locked & set(incompatible_locked_candidate_ids))
    if conflicts:
        raise StageContractError("LOCK_CONFLICT", candidate_ids=tuple(conflicts))

    affected_access = tuple(
        item for item in option.access.candidate_objects
        if str(item.attributes["premise_id"]) in changed
    )
    affected_pbos = {str(item.attributes["pbo_candidate_id"]) for item in affected_access}
    affected_bpes = {
        bpe.candidate_id for bpe in option.aggregation.candidate_objects
        if affected_pbos & set(bpe.source_objects)
    }
    affected: set[str] = set(affected_pbos) | affected_bpes
    affected.update(item.candidate_id for item in affected_access)

    relation_scope = affected_pbos | affected_bpes | {f"IMB:{value}" for value in changed}
    for relation in option.logical_tree.candidate_relations:
        if relation.source_object_id in relation_scope or relation.target_object_id in relation_scope:
            affected.add(relation.candidate_id)
    for candidate in option.routing.candidate_objects:
        if str(candidate.attributes.get("bpe_candidate_id")) in affected_bpes:
            affected.add(candidate.candidate_id)
    if option.capacity is not None:
        for requirement in option.capacity.requirements:
            if (
                requirement.source_object_id in relation_scope
                or requirement.target_object_id in relation_scope
            ):
                affected.add(requirement.requirement_id)

    invalidated = tuple(sorted(affected - locked - suppressed))
    payload = {
        "changed_premise_ids": list(changed),
        "affected_bpe_ids": sorted(affected_bpes),
        "invalidated_candidate_ids": list(invalidated),
        "preserved_locked_candidate_ids": sorted(locked),
        "suppressed_candidate_ids": sorted(suppressed),
    }
    return Eja02LocalRecomputePlan(
        changed,
        tuple(payload["affected_bpe_ids"]),
        invalidated,
        tuple(payload["preserved_locked_candidate_ids"]),
        tuple(payload["suppressed_candidate_ids"]),
        _digest(payload),
    )


__all__ = ["Eja02LocalRecomputePlan", "plan_eja02_local_recompute"]
