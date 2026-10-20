"""In-memory, version-pinned candidate review; never a fact/publication writer.

MODIFY takes a shallow ``attributes`` patch and, for objects, WKB hex (or None)
in ``proposed_geometry_wkb``. Relations instead accept ``source_object_id`` and
``target_object_id``. No other model fields are writable.

Impact is conservative reachability through explicit relation endpoints and
source references, including old and new endpoints. It is not a spatial query
or an inferred engineering dependency direction. External references appear in
the preview, but only candidate copies can be invalidated. Prior constraint
results remain as evidence; invalidation never runs or fabricates validation.

Journal ``before``/``after`` values are complete Scenario records. ``decisions``
contains only legal model transitions. MODIFY of an already REVIEWED candidate
and UNDO are journal events, not fictitious ReviewDecision transitions. Supply
the returned transaction's ``decision_id`` to undo the last active transaction.
Revisions increase even on undo; history is append-only. This local session has
no persistence, multi-user approval, revalidation API, or publication authority.
"""

from __future__ import annotations

import json
from collections import defaultdict, deque
from collections.abc import Mapping, Sequence
from dataclasses import fields
from datetime import datetime, timezone
from enum import Enum
from threading import RLock
from typing import Any
from uuid import uuid4

from shapely.errors import ShapelyError

from .models import (
    MODEL_SCHEMA_VERSION,
    CandidateObject,
    CandidateRelation,
    ConstraintResult,
    ConstraintStatus,
    DesignStatus,
    ReviewDecision,
    Scenario,
)
from .qgis_adapter import DesignQgisAdapter, QgisReviewAction, QgisReviewRequest

Candidate = CandidateObject | CandidateRelation


class ReviewError(ValueError):
    """The request cannot be applied; session state has not changed."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "REVIEW_INVALID",
        **context: Any,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.context = context


def _json_copy(value: Any) -> Any:
    """Detach without JSON's silent coercion of non-string mapping keys."""
    def validate(item: Any) -> None:
        if isinstance(item, Mapping):
            if not all(isinstance(key, str) for key in item):
                raise ReviewError("JSON mapping keys must be strings")
            for child in item.values():
                validate(child)
        elif isinstance(item, (list, tuple)):
            for child in item:
                validate(child)

    try:
        validate(value)
        return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))
    except (TypeError, ValueError, RecursionError) as exc:
        raise ReviewError(f"Invalid JSON review data: {exc}") from exc


def _candidates(scenario: Scenario) -> dict[str, Candidate]:
    return {item.candidate_id: item for item in
            [*scenario.candidate_objects, *scenario.candidate_relations]}


def _preflight_sequence(value: Any, member_type: type, field_name: str) -> None:
    if not isinstance(value, (list, tuple)) or not all(
        isinstance(item, member_type) for item in value
    ):
        raise ReviewError(f"{field_name} must be a list/tuple of {member_type.__name__} values")


def _preflight_references(value: Any, field_name: str) -> None:
    _preflight_sequence(value, str, field_name)
    if any(not item.strip() for item in value):
        raise ReviewError(f"{field_name} must contain non-empty strings")


def _preflight_mapping(value: Any, field_name: str) -> None:
    if not isinstance(value, Mapping):
        raise ReviewError(f"{field_name} must be a mapping")


def _preflight_scenario(scenario: Scenario) -> None:
    """Check mutable containers before model list()/dict() calls lose evidence.

    Scalar semantics and JSON values remain subject to the existing model
    validation. Do not repair or normalize caller-owned reference containers.
    """
    _preflight_mapping(scenario.metadata, "metadata")
    for field_name, member_type in (
        ("candidate_objects", CandidateObject), ("candidate_relations", CandidateRelation),
    ):
        candidates = getattr(scenario, field_name)
        _preflight_sequence(candidates, member_type, field_name)
        for candidate in candidates:
            _preflight_references(candidate.source_objects, "source_objects")
            _preflight_mapping(candidate.attributes, "attributes")
            _preflight_mapping(candidate.extensions, "extensions")
            _preflight_sequence(candidate.constraint_results, ConstraintResult, "constraint_results")
            for constraint in candidate.constraint_results:
                _preflight_references(constraint.candidate_ids, "candidate_ids")
                _preflight_mapping(constraint.details, "details")


def _scenario_copy(scenario: Scenario) -> Scenario:
    try:
        _preflight_scenario(scenario)
        return Scenario.from_record(_json_copy(scenario.to_record()))
    except (ValueError, TypeError, KeyError, AttributeError, ShapelyError, RecursionError) as exc:
        raise ReviewError(f"Invalid Scenario: {exc}") from exc


def _request_copy(request: QgisReviewRequest) -> QgisReviewRequest:
    if not isinstance(request, QgisReviewRequest):
        raise ReviewError("request must be a QgisReviewRequest")
    # The envelope is mutable. Reconstruct from raw fields, before its serializer
    # can coerce invalid values (e.g. string missing_information) into valid ones.
    raw = {item.name: getattr(request, item.name) for item in fields(QgisReviewRequest)}
    if not isinstance(raw["missing_information"], (list, tuple)):
        raise ReviewError("missing_information must be a list of strings")
    if isinstance(raw["action"], Enum):
        raw["action"] = raw["action"].value
    try:
        result = QgisReviewRequest(**_json_copy(raw))
    except (ValueError, TypeError) as exc:
        raise ReviewError(f"Invalid review request: {exc}") from exc
    if result.action is not QgisReviewAction.MODIFY and result.proposed_changes:
        raise ReviewError("proposed_changes are only allowed for MODIFY")
    if result.action is not QgisReviewAction.NEEDS_INFORMATION and (
        result.missing_information or result.responsible_role is not None
    ):
        raise ReviewError("missing_information and responsible_role require NEEDS_INFORMATION")
    if result.action is not QgisReviewAction.UNDO and result.decision_id is not None:
        raise ReviewError("decision_id is only supplied for UNDO")
    return result


class ReviewService:
    """Own detached candidate snapshots and a local, append-only audit journal."""

    def __init__(
        self,
        scenarios: Sequence[Scenario],
        *,
        alternatives: Mapping[str, Mapping[str, Sequence[str]]] | None = None,
    ) -> None:
        if not isinstance(scenarios, Sequence) or isinstance(scenarios, (str, bytes)):
            raise ReviewError("scenarios must be a sequence of Scenario values")
        if not all(isinstance(item, Scenario) for item in scenarios):
            raise ReviewError("scenarios must contain Scenario values")
        copied = [_scenario_copy(item) for item in scenarios]
        for scenario in copied:
            if scenario.schema_version != MODEL_SCHEMA_VERSION:
                raise ReviewError(f"Unsupported schema_version: {scenario.schema_version}")
            for candidate in _candidates(scenario).values():
                if (candidate.input_version, candidate.rule_version) != (
                    scenario.input_version, scenario.rule_version
                ):
                    raise ReviewError(f"Candidate version mismatch: {candidate.candidate_id}")
        if alternatives is not None and not isinstance(alternatives, Mapping):
            raise ReviewError("alternatives must be a mapping")
        groups = _json_copy({} if alternatives is None else alternatives)
        for candidates in groups.values():
            if not isinstance(candidates, dict):
                raise ReviewError("alternative groups must be mappings")
            if not all(isinstance(choices, list) for choices in candidates.values()):
                raise ReviewError("alternative choices must be sequences of candidate IDs")
        try:
            # Reuse adapter validation for scenario uniqueness and alternatives.
            DesignQgisAdapter(copied, alternatives=groups)
            for candidates in groups.values():
                for candidate_id, choices in candidates.items():
                    if candidate_id in choices or len(choices) != len(set(choices)):
                        raise ReviewError("alternative candidates must be distinct, without self-reference")
        except (ValueError, TypeError, AttributeError) as exc:
            raise ReviewError(f"Invalid scenarios/alternatives: {exc}") from exc
        self._scenarios = {item.scenario_id: item for item in copied}
        self._alternatives = groups
        self._revisions = {item.scenario_id: 0 for item in copied}
        self._history: dict[str, list[dict[str, Any]]] = {item.scenario_id: [] for item in copied}
        self._active: dict[str, list[dict[str, Any]]] = {item.scenario_id: [] for item in copied}
        self._lock = RLock()

    def _scenario(self, scenario_id: str) -> Scenario:
        if not isinstance(scenario_id, str) or scenario_id not in self._scenarios:
            raise ReviewError(
                f"Unknown scenario_id: {scenario_id!r}",
                code="REVIEW_SCENARIO_NOT_FOUND",
                scenario_id=scenario_id,
            )
        return self._scenarios[scenario_id]

    def scenario(self, scenario_id: str) -> Scenario:
        with self._lock:
            return _scenario_copy(self._scenario(scenario_id))

    def revision(self, scenario_id: str) -> int:
        with self._lock:
            self._scenario(scenario_id)
            return self._revisions[scenario_id]

    def history(self, scenario_id: str) -> list[dict[str, Any]]:
        with self._lock:
            self._scenario(scenario_id)
            return _json_copy(self._history[scenario_id])

    def preview(self, request: QgisReviewRequest) -> dict[str, Any]:
        """Validate and show exactly the proposed snapshot, without mutation."""
        with self._lock:
            return _json_copy(self._prepare(_request_copy(request)))

    def apply(self, request: QgisReviewRequest, *, expected_revision: int) -> dict[str, Any]:
        with self._lock:
            intent = _request_copy(request)
            scenario = self._scenario(intent.scenario_id)
            revision = self._revisions[scenario.scenario_id]
            if type(expected_revision) is not int or expected_revision != revision:
                raise ReviewError(
                    f"expected_revision must match current revision {revision}",
                    code="REVIEW_REVISION_CONFLICT",
                    expected=revision,
                    actual=expected_revision,
                )
            transaction = self._prepare(intent)
            decision_id = str(uuid4())  # Audit identity only; never a business CODE.
            decided_at = datetime.now(timezone.utc)
            transitions = transaction.pop("transitions")
            decisions = []
            for index, transition in enumerate(transitions):
                decisions.append(ReviewDecision(
                    decision_id=decision_id if index == len(transitions) - 1 else str(uuid4()),
                    scenario_id=intent.scenario_id, candidate_id=intent.candidate_id,
                    from_status=transition["before"]["design_status"],
                    to_status=transition["after"]["design_status"],
                    actor=intent.actor, reason=intent.reason, decided_at=decided_at,
                    before=transition["before"], after=transition["after"],
                    affected_object_ids=transaction["affected_object_ids"],
                ).to_record())
            transaction.update(
                decision_id=decision_id, actor=intent.actor, reason=intent.reason,
                decided_at=decided_at.isoformat(), decisions=decisions,
                request=intent.to_record(), revision_before=revision, revision_after=revision + 1,
            )
            # Validate and detach every output before the single commit boundary.
            updated = Scenario.from_record(transaction["after"])
            stored = _json_copy(transaction)
            returned = _json_copy(stored)
            history = [*self._history[scenario.scenario_id], stored]
            active = self._active[scenario.scenario_id]
            active = active[:-1] if intent.action is QgisReviewAction.UNDO else [*active, stored]
            self._scenarios[scenario.scenario_id] = updated
            self._history[scenario.scenario_id] = history
            self._active[scenario.scenario_id] = active
            self._revisions[scenario.scenario_id] = revision + 1
            return returned

    def restore(self, transaction: Mapping[str, Any]) -> dict[str, Any]:
        """Replay one persisted transaction after recomputing its semantics.

        Audit identities and timestamps are preserved from the journal, while
        every state-dependent field is derived again from the current snapshot.
        The service is mutated only after the complete transaction validates.
        """

        with self._lock:
            if not isinstance(transaction, Mapping):
                raise ReviewError("Persisted transaction must be a mapping")
            try:
                stored = _json_copy(transaction)
                required_audit = {
                    "decision_id", "actor", "reason", "decided_at", "decisions",
                    "request", "revision_before", "revision_after",
                }
                request_record = stored["request"]
                if not isinstance(request_record, Mapping):
                    raise ReviewError("Persisted transaction request must be a mapping")
                intent = _request_copy(QgisReviewRequest(**request_record))
                scenario = self._scenario(intent.scenario_id)
                revision = self._revisions[scenario.scenario_id]
                if type(stored["revision_before"]) is not int or stored["revision_before"] != revision:
                    raise ReviewError("Persisted transaction revision_before is out of sequence")
                if type(stored["revision_after"]) is not int or stored["revision_after"] != revision + 1:
                    raise ReviewError("Persisted transaction revision_after is out of sequence")

                expected = self._prepare(intent, legacy_lock_status=True)
                transitions = expected.pop("transitions")
                expected_keys = set(expected) | required_audit
                if set(stored) != expected_keys:
                    raise ReviewError("Persisted transaction has an unknown or incomplete structure")
                for key, value in expected.items():
                    if stored[key] != value:
                        raise ReviewError(f"Persisted transaction replay mismatch: {key}")
                if stored["request"] != intent.to_record():
                    raise ReviewError("Persisted transaction request is not canonical")
                if (stored["actor"], stored["reason"]) != (intent.actor, intent.reason):
                    raise ReviewError("Persisted transaction actor/reason mismatch")
                decision_id = stored["decision_id"]
                if not isinstance(decision_id, str) or not decision_id.strip():
                    raise ReviewError("Persisted transaction decision_id is invalid")
                if any(
                    item.get("decision_id") == decision_id
                    for history in self._history.values()
                    for item in history
                ):
                    raise ReviewError("Persisted transaction decision_id is duplicated")
                try:
                    decided_at = datetime.fromisoformat(stored["decided_at"])
                except (TypeError, ValueError) as exc:
                    raise ReviewError("Persisted transaction decided_at is invalid") from exc
                if decided_at.tzinfo is None or decided_at.utcoffset() is None:
                    raise ReviewError("Persisted transaction decided_at must be timezone-aware")

                decisions = stored["decisions"]
                if not isinstance(decisions, list) or len(decisions) != len(transitions):
                    raise ReviewError("Persisted transaction decisions do not match transitions")
                nested_ids: list[str] = []
                for index, (record, transition) in enumerate(zip(decisions, transitions)):
                    decision = ReviewDecision.from_record(record)
                    canonical = decision.to_record()
                    if canonical != record:
                        raise ReviewError("Persisted ReviewDecision is not canonical")
                    if (
                        decision.scenario_id != intent.scenario_id
                        or decision.candidate_id != intent.candidate_id
                        or decision.actor != intent.actor
                        or decision.reason != intent.reason
                        or decision.decided_at != decided_at
                        or decision.before != transition["before"]
                        or decision.after != transition["after"]
                        or decision.affected_object_ids != stored["affected_object_ids"]
                    ):
                        raise ReviewError("Persisted ReviewDecision does not match replayed transition")
                    nested_ids.append(decision.decision_id)
                    if index == len(decisions) - 1 and decision.decision_id != decision_id:
                        raise ReviewError("Final ReviewDecision identity mismatch")
                if len(nested_ids) != len(set(nested_ids)):
                    raise ReviewError("Persisted ReviewDecision identities are duplicated")

                updated = Scenario.from_record(stored["after"])
                history = [*self._history[scenario.scenario_id], stored]
                active = self._active[scenario.scenario_id]
                active = (
                    active[:-1]
                    if intent.action is QgisReviewAction.UNDO
                    else [*active, stored]
                )
            except ReviewError:
                raise
            except (KeyError, TypeError, ValueError, AttributeError, ShapelyError) as exc:
                raise ReviewError(f"Invalid persisted transaction: {exc}") from exc

            self._scenarios[scenario.scenario_id] = updated
            self._history[scenario.scenario_id] = history
            self._active[scenario.scenario_id] = active
            self._revisions[scenario.scenario_id] = revision + 1
            return _json_copy(stored)

    def _prepare(self, intent: QgisReviewRequest, *, legacy_lock_status=False) -> dict[str, Any]:
        scenario = self._scenario(intent.scenario_id)
        if (intent.expected_input_version, intent.expected_rule_version) != (
            scenario.input_version, scenario.rule_version
        ):
            raise ReviewError(
                "Input/rule version conflict; reload the versioned scenario",
                code="REVIEW_VERSION_CONFLICT",
            )
        if intent.candidate_id not in _candidates(scenario):
            raise ReviewError(
                f"Unknown candidate_id: {intent.candidate_id}",
                code="REVIEW_CANDIDATE_NOT_FOUND",
                candidate_id=intent.candidate_id,
            )
        before = scenario.to_record()
        result = {
            "scenario_id": intent.scenario_id, "candidate_id": intent.candidate_id,
            "action": intent.action.value, "input_version": scenario.input_version,
            "rule_version": scenario.rule_version, "revision": self._revisions[intent.scenario_id],
            "before": before, "transitions": [], "undo_of": None,
        }
        if intent.action is QgisReviewAction.UNDO:
            active = self._active[intent.scenario_id]
            if not active or (active[-1]["decision_id"], active[-1]["candidate_id"]) != (
                intent.decision_id, intent.candidate_id
            ):
                raise ReviewError(
                    "UNDO must match the last active decision_id and candidate_id",
                    code="REVIEW_STATE_CONFLICT",
                    candidate_id=intent.candidate_id,
                )
            prior = active[-1]
            if (
                prior["action"] == "UNLOCK"
                and intent.actor != prior["actor"]
            ):
                raise ReviewError(
                    "Only the original lock owner may undo a release",
                    code="REVIEW_LOCK_OWNER_CONFLICT",
                )
            result.update(
                after=prior["before"], undo_of=prior["decision_id"],
                affected_object_ids=prior["affected_object_ids"],
                affected_source_object_ids=prior["affected_source_object_ids"],
                impact_links=prior["impact_links"], invalidated_candidate_ids=[],
                requires_revalidation=prior["action"] == "UNLOCK" or any(
                    constraint["details"].get("review_invalidation")
                    for key in ("candidate_objects", "candidate_relations")
                    for candidate in prior["before"][key]
                    for constraint in candidate["constraint_results"]
                ),
            )
            return result

        if intent.action is QgisReviewAction.UNLOCK:
            return self._prepare_unlock(scenario, intent, result)

        stage_locks = scenario.metadata.get("staged_manual_locks", {})
        if not isinstance(stage_locks, Mapping):
            raise ReviewError("Invalid stage LOCK metadata", code="REVIEW_STATE_CONFLICT")
        if not legacy_lock_status and intent.candidate_id in stage_locks and intent.action in {
            QgisReviewAction.ACCEPT, QgisReviewAction.NEEDS_INFORMATION,
        }:
            raise ReviewError("Release protection before changing the reviewed value", code="REVIEW_LOCK_CONFLICT")

        choices = scenario.metadata.get("staged_review_choices", {})
        if not isinstance(choices, Mapping):
            raise ReviewError("Invalid stage choices", code="REVIEW_STAGE_STATE_INVALID")
        for choice in choices.values():
            if (
                not isinstance(choice, Mapping)
                or not isinstance(choice.get("decision"), Mapping)
                or not isinstance(choice.get("blocked_candidate_ids"), list)
            ):
                raise ReviewError("Invalid stage choices", code="REVIEW_STAGE_STATE_INVALID")
            if (
                choice["decision"].get("decision") == "NEEDS_INFORMATION"
                and intent.candidate_id in choice["blocked_candidate_ids"]
                and intent.action in {QgisReviewAction.ACCEPT, QgisReviewAction.MODIFY}
            ):
                raise ReviewError(
                    "Resolve the original stage information request before downstream approval",
                    code="REVIEW_STAGE_INFORMATION_REQUIRED",
                    candidate_id=intent.candidate_id,
                )
        after = _scenario_copy(scenario)
        candidates = _candidates(after)
        candidate = candidates[intent.candidate_id]
        if candidate.design_status not in {
            DesignStatus.CANDIDATE, DesignStatus.REVIEWED, DesignStatus.NEEDS_INFORMATION
        }:
            raise ReviewError(
                "Candidate is terminal; UNDO its decision before further review",
                code="REVIEW_STATE_CONFLICT",
                candidate_id=intent.candidate_id,
            )
        if intent.action is QgisReviewAction.ACCEPT:
            self._check_accept(candidate, intent.scenario_id)
        if intent.action is QgisReviewAction.MODIFY:
            self._modify(candidate, intent.proposed_changes, scenario)

        invalidates = intent.action in {QgisReviewAction.MODIFY, QgisReviewAction.REJECT}
        if invalidates:
            affected, source_ids, links = self._impact(scenario, after, intent.candidate_id)
            stage_locks = scenario.metadata.get("staged_manual_locks", {})
            if not isinstance(stage_locks, Mapping):
                raise ReviewError("Invalid stage LOCK metadata", code="REVIEW_STATE_CONFLICT")
            if set(stage_locks) & {intent.candidate_id, *affected}:
                raise ReviewError(
                    "Stage LOCK protects the candidate or affected dependencies",
                    code="REVIEW_LOCK_CONFLICT", candidate_id=intent.candidate_id,
                )
            protected = [cid for cid in affected if cid != intent.candidate_id and
                         candidates[cid].design_status in {
                             DesignStatus.APPROVED, DesignStatus.PUBLISHED
                         }]
            if protected:
                raise ReviewError(
                    f"Impact would change approved/published dependencies {protected}; UNDO first",
                    code="REVIEW_STATE_CONFLICT",
                    candidate_id=intent.candidate_id,
                )
            for cid in affected:
                self._invalidate(candidates[cid], intent, self._revisions[intent.scenario_id] + 1)
        else:
            affected, source_ids, links = [intent.candidate_id], list(candidate.source_objects), []

        transitions = result["transitions"]
        if candidate.design_status is not DesignStatus.REVIEWED:
            self._transition(candidate, DesignStatus.REVIEWED, transitions)
        target = {
            QgisReviewAction.ACCEPT: DesignStatus.APPROVED,
            QgisReviewAction.REJECT: DesignStatus.REJECTED,
            QgisReviewAction.NEEDS_INFORMATION: DesignStatus.NEEDS_INFORMATION,
        }.get(intent.action)
        if target is not None:
            self._transition(candidate, target, transitions)
        result.update(
            after=after.to_record(), affected_object_ids=affected,
            affected_source_object_ids=source_ids, impact_links=links,
            invalidated_candidate_ids=affected if invalidates else [],
            requires_revalidation=invalidates,
        )
        return result

    def _prepare_unlock(self, scenario, intent, result):
        from cad2gis.scene.models import fingerprint

        locks = scenario.metadata.get("staged_manual_locks", {})
        lock = locks.get(intent.candidate_id) if isinstance(locks, Mapping) else None
        if lock is None:
            raise ReviewError("No persisted stage lock", code="REVIEW_LOCK_NOT_FOUND")
        if not isinstance(lock, Mapping) or not all(
            isinstance(lock.get(key), str) and lock[key].strip()
            for key in ("actor", "reason", "stage_run_id", "value_digest")
        ):
            raise ReviewError("Invalid persisted lock", code="REVIEW_LOCK_CHANGED")
        if intent.actor != lock["actor"]:
            raise ReviewError("Original lock owner required", code="REVIEW_LOCK_OWNER_CONFLICT")
        if fingerprint(dict(lock)) != intent.lock_digest:
            raise ReviewError("Persisted lock source changed", code="REVIEW_LOCK_CHANGED")
        candidate = _candidates(scenario)[intent.candidate_id]
        if fingerprint(candidate.to_record()) != lock["value_digest"]:
            raise ReviewError("Locked candidate changed", code="REVIEW_LOCK_VALUE_CHANGED")
        after = _scenario_copy(scenario)
        after.metadata["staged_manual_locks"].pop(intent.candidate_id)
        releases = after.metadata.setdefault("staged_lock_releases", [])
        if not isinstance(releases, list):
            raise ReviewError("Invalid release history", code="REVIEW_STATE_CONFLICT")
        releases.append({
            "candidate_id": intent.candidate_id, "lock": _json_copy(lock),
            "lock_digest": intent.lock_digest, "actor": intent.actor,
            "reason": intent.reason,
        })
        affected, source_ids, links = self._impact(scenario, after, intent.candidate_id)
        result.update(
            after=after.to_record(), affected_object_ids=affected,
            affected_source_object_ids=source_ids, impact_links=links,
            invalidated_candidate_ids=[], requires_revalidation=True,
        )
        return result

    def _check_accept(self, candidate: Candidate, scenario_id: str) -> None:
        if self._alternatives.get(scenario_id, {}).get(candidate.candidate_id):
            raise ReviewError(
                "AMBIGUOUS: select a concrete alternative candidate before ACCEPT",
                code="REVIEW_STATE_CONFLICT",
                candidate_id=candidate.candidate_id,
            )
        if not candidate.constraint_results:
            raise ReviewError(
                "ACCEPT requires non-empty constraint evidence",
                code="REVIEW_STATE_CONFLICT",
                candidate_id=candidate.candidate_id,
            )
        for constraint in candidate.constraint_results:
            if constraint.details.get("review_invalidation"):
                raise ReviewError(
                    "Invalidated constraints require revalidation before ACCEPT",
                    code="REVIEW_STATE_CONFLICT",
                    candidate_id=candidate.candidate_id,
                )
            if constraint.hard_constraint and constraint.status in {
                ConstraintStatus.FAIL, ConstraintStatus.UNVERIFIABLE, ConstraintStatus.ERROR
            }:
                raise ReviewError(
                    f"Blocking hard constraint: {constraint.rule_id} ({constraint.status.value})",
                    code="REVIEW_STATE_CONFLICT",
                    candidate_id=candidate.candidate_id,
                )
        self._check_resource_budget(candidate, scenario_id)

    def _check_resource_budget(self, candidate: Candidate, scenario_id: str) -> None:
        budget = candidate.extensions.get("resource_budget")
        if budget is None:
            return
        if not isinstance(budget, Mapping):
            raise ReviewError("Candidate resource budget must be a mapping")
        resource_type = budget.get("resource_type")
        resource_id = budget.get("resource_id")
        available = budget.get("available_units")
        units = budget.get("units_per_candidate")
        if (
            not isinstance(resource_type, str)
            or not resource_type.strip()
            or not isinstance(resource_id, str)
            or not resource_id.strip()
            or isinstance(available, bool)
            or not isinstance(available, int)
            or available < 0
            or isinstance(units, bool)
            or not isinstance(units, int)
            or units < 1
        ):
            raise ReviewError("Candidate resource budget is invalid")
        group: list[tuple[Candidate, Mapping[str, Any]]] = []
        for peer in _candidates(self._scenario(scenario_id)).values():
            peer_budget = peer.extensions.get("resource_budget")
            if not isinstance(peer_budget, Mapping):
                continue
            if (
                peer_budget.get("resource_type") == resource_type
                and peer_budget.get("resource_id") == resource_id
            ):
                group.append((peer, peer_budget))
        if any(
            peer_budget.get("available_units") != available
            or peer_budget.get("units_per_candidate") != units
            for _peer, peer_budget in group
        ):
            raise ReviewError(
                "Candidate resource budget evidence conflicts within scenario",
                code="REVIEW_RESOURCE_CONFLICT",
                resource_id=resource_id,
            )
        consumed = sum(
            int(peer_budget["units_per_candidate"])
            for peer, peer_budget in group
            if peer.design_status in {DesignStatus.APPROVED, DesignStatus.PUBLISHED}
        )
        if consumed + units > available:
            raise ReviewError(
                f"Candidate exceeds available port resource budget for {resource_id}",
                code="REVIEW_RESOURCE_CONFLICT",
                resource_id=resource_id,
            )

    @staticmethod
    def _modify(candidate: Candidate, changes: dict[str, Any], scenario: Scenario) -> None:
        allowed = {"attributes"}
        allowed.update({"proposed_geometry_wkb"} if isinstance(candidate, CandidateObject)
                       else {"source_object_id", "target_object_id"})
        if set(changes) - allowed:
            raise ReviewError(f"MODIFY fields not allowed: {sorted(set(changes) - allowed)}")
        record = candidate.to_record()
        if "attributes" in changes:
            attributes = changes["attributes"]
            if not isinstance(attributes, dict):
                raise ReviewError("attributes must be a mapping")
            if any(key.strip().upper() == "CODE" for key in attributes):
                raise ReviewError("Formal CODE cannot be modified")
            record["attributes"].update(attributes)
        record.update({key: value for key, value in changes.items() if key != "attributes"})
        try:
            modified = type(candidate).from_record(record)
        except (ValueError, TypeError, ShapelyError) as exc:
            raise ReviewError(f"Invalid candidate modification: {exc}") from exc
        if isinstance(modified, CandidateObject):
            geometry = modified.proposed_geometry
            if geometry is not None and not geometry.is_valid:
                raise ReviewError("proposed_geometry_wkb must contain valid geometry")
            candidate.proposed_geometry = geometry
        else:
            known_ids = {item.candidate_id for item in scenario.candidate_objects}
            for item in _candidates(scenario).values():
                known_ids.update(item.source_objects)
                if isinstance(item, CandidateRelation):
                    known_ids.update((item.source_object_id, item.target_object_id))
            if modified.source_object_id == modified.target_object_id:
                raise ReviewError("Relation endpoints cannot form a self-loop")
            if {modified.source_object_id, modified.target_object_id} - known_ids:
                raise ReviewError("Relation endpoints require explicit scenario/source references")
            candidate.source_object_id = modified.source_object_id
            candidate.target_object_id = modified.target_object_id
        candidate.attributes = modified.attributes

    @staticmethod
    def _impact(
        before: Scenario, after: Scenario, candidate_id: str,
    ) -> tuple[list[str], list[str], list[dict[str, str]]]:
        edges: set[tuple[str, str, str]] = set()
        for scenario in (before, after):
            for candidate in _candidates(scenario).values():
                edges.update((candidate.candidate_id, ref, "source_objects")
                             for ref in candidate.source_objects)
                if isinstance(candidate, CandidateRelation):
                    edges.add((candidate.candidate_id, candidate.source_object_id, "source_object_id"))
                    edges.add((candidate.candidate_id, candidate.target_object_id, "target_object_id"))
        graph: dict[str, set[str]] = defaultdict(set)
        for owner, reference, _ in edges:
            graph[owner].add(reference)
            graph[reference].add(owner)
        reached = {candidate_id}
        pending = deque([candidate_id])
        while pending:
            for neighbor in sorted(graph[pending.popleft()] - reached):
                reached.add(neighbor)
                pending.append(neighbor)
        candidate_ids = set(_candidates(after))
        return (
            sorted(reached & candidate_ids), sorted(reached - candidate_ids),
            [{"candidate_id": owner, "reference": reference, "field": field}
             for owner, reference, field in sorted(edges) if owner in reached],
        )

    @staticmethod
    def _invalidate(candidate: Candidate, intent: QgisReviewRequest, revision: int) -> None:
        for constraint in candidate.constraint_results:
            # Keep the original validation evidence at a fixed depth. Every
            # intermediate invalidation already exists in the full journal;
            # embedding it again here would make ordinary edits recurse forever.
            invalidation = constraint.details.get("review_invalidation")
            if isinstance(invalidation, Mapping) and isinstance(invalidation.get("previous_result"), Mapping):
                previous = _json_copy(invalidation["previous_result"])
            else:
                previous = constraint.to_record()
            constraint.status = ConstraintStatus.UNVERIFIABLE
            constraint.details["review_invalidation"] = {
                "candidate_id": intent.candidate_id, "action": intent.action.value,
                "reason": intent.reason, "revision": revision,
                "previous_result": previous,
            }

    @staticmethod
    def _transition(candidate: Candidate, status: DesignStatus, transitions: list) -> None:
        before = candidate.to_record()
        candidate.transition_to(status)
        transitions.append({"before": before, "after": candidate.to_record()})


__all__ = ["ReviewError", "ReviewService"]
