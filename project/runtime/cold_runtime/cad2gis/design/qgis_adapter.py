"""Pure-Python, read-only data contract for a future QGIS design-review dock.

The adapter projects stable assisted-design models into JSON-safe map payloads
and creates version-pinned review requests.  It deliberately contains no
PyQGIS imports, does not apply domain state transitions, and never edits source
fact layers.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from .models import CandidateObject, CandidateRelation, Scenario, ScoreBreakdown

Candidate = CandidateObject | CandidateRelation


class QgisReviewAction(str, Enum):
    ACCEPT = "ACCEPT"
    MODIFY = "MODIFY"
    REJECT = "REJECT"
    NEEDS_INFORMATION = "NEEDS_INFORMATION"
    UNDO = "UNDO"
    UNLOCK = "UNLOCK"


QGIS_INTERFACE_ACTIONS = (
    "ACCEPT",
    "SELECT_ALTERNATIVE",
    "MANUAL_SELECT",
    "MODIFY",
    "PREVIEW_MODIFICATION",
    "REJECT",
    "NEEDS_INFORMATION",
    "UNDO",
    "PREVIOUS",
    "NEXT",
)


def _require_text(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string")
    return value


def _json_copy(value: Any) -> Any:
    return json.loads(json.dumps(value, ensure_ascii=False))


def _string_list(
    values: Sequence[str] | None,
    field_name: str,
) -> list[str]:
    if values is None:
        return []
    if isinstance(values, (str, bytes)):
        raise TypeError(f"{field_name} must be a sequence of strings")
    return [_require_text(item, field_name) for item in values]


@dataclass
class QgisReviewRequest:
    """A UI intent envelope for the future domain review service."""

    scenario_id: str
    candidate_id: str
    action: QgisReviewAction
    actor: str
    reason: str
    expected_input_version: str
    expected_rule_version: str
    proposed_changes: dict[str, Any] = field(default_factory=dict)
    missing_information: list[str] = field(default_factory=list)
    responsible_role: str | None = None
    decision_id: str | None = None
    lock_digest: str | None = None

    def __post_init__(self) -> None:
        self.scenario_id = _require_text(self.scenario_id, "scenario_id")
        self.candidate_id = _require_text(self.candidate_id, "candidate_id")
        try:
            self.action = QgisReviewAction(self.action)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"unsupported QGIS review action: {self.action!r}") from exc
        self.actor = _require_text(self.actor, "actor")
        self.reason = _require_text(self.reason, "reason")
        self.expected_input_version = _require_text(
            self.expected_input_version, "expected_input_version"
        )
        self.expected_rule_version = _require_text(
            self.expected_rule_version, "expected_rule_version"
        )
        if not isinstance(self.proposed_changes, Mapping):
            raise TypeError("proposed_changes must be a mapping")
        self.proposed_changes = _json_copy(dict(self.proposed_changes))
        self.missing_information = _string_list(
            self.missing_information, "missing_information"
        )
        if self.responsible_role is not None:
            self.responsible_role = _require_text(
                self.responsible_role, "responsible_role"
            )
        if self.decision_id is not None:
            self.decision_id = _require_text(self.decision_id, "decision_id")

        if self.action is QgisReviewAction.MODIFY and not self.proposed_changes:
            raise ValueError("MODIFY requires proposed_changes")
        if self.action is QgisReviewAction.NEEDS_INFORMATION:
            if not self.missing_information:
                raise ValueError("NEEDS_INFORMATION requires missing_information")
            if self.responsible_role is None:
                raise ValueError("NEEDS_INFORMATION requires responsible_role")
        if self.action is QgisReviewAction.UNDO and self.decision_id is None:
            raise ValueError("UNDO requires decision_id")
        if self.action is QgisReviewAction.UNLOCK:
            if not isinstance(self.lock_digest, str) or not re.fullmatch(
                r"[0-9a-fA-F]{64}", self.lock_digest
            ):
                raise ValueError("UNLOCK requires the complete original lock digest")
            self.lock_digest = self.lock_digest.lower()
        elif self.lock_digest is not None:
            raise ValueError("lock_digest belongs only to UNLOCK")

    def to_record(self) -> dict[str, Any]:
        result = {
            "scenario_id": self.scenario_id,
            "candidate_id": self.candidate_id,
            "action": self.action.value,
            "actor": self.actor,
            "reason": self.reason,
            "expected_input_version": self.expected_input_version,
            "expected_rule_version": self.expected_rule_version,
            "proposed_changes": _json_copy(self.proposed_changes),
            "missing_information": list(self.missing_information),
            "responsible_role": self.responsible_role,
            "decision_id": self.decision_id,
        }
        if self.action is QgisReviewAction.UNLOCK:
            result["lock_digest"] = self.lock_digest
        return result


class DesignQgisAdapter:
    """Project immutable design-review data into QGIS-facing payloads."""

    def __init__(
        self,
        scenarios: Sequence[Scenario],
        *,
        evidence: Mapping[str, Mapping[str, Sequence[Mapping[str, Any]]]] | None = None,
        scores: Mapping[str, ScoreBreakdown] | None = None,
        alternatives: Mapping[str, Mapping[str, Sequence[str]]] | None = None,
    ) -> None:
        if isinstance(scenarios, (str, bytes)) or not all(
            isinstance(item, Scenario) for item in scenarios
        ):
            raise TypeError("scenarios must contain Scenario values")
        copied = [Scenario.from_record(item.to_record()) for item in scenarios]
        scenario_ids = [item.scenario_id for item in copied]
        if len(scenario_ids) != len(set(scenario_ids)):
            raise ValueError("scenario_id values must be unique")
        self._scenarios = {item.scenario_id: item for item in copied}
        self._evidence = _json_copy(dict(evidence or {}))
        self._scores = {
            scenario_id: ScoreBreakdown.from_record(score.to_record())
            for scenario_id, score in (scores or {}).items()
        }
        self._alternatives = {
            scenario_id: {
                candidate_id: _string_list(values, "alternative candidate_id")
                for candidate_id, values in candidates.items()
            }
            for scenario_id, candidates in (alternatives or {}).items()
        }
        self._validate_references()

    def _validate_references(self) -> None:
        for scenario_id in [*self._evidence, *self._scores, *self._alternatives]:
            if scenario_id not in self._scenarios:
                raise ValueError(f"unknown scenario_id: {scenario_id}")
        for scenario_id, candidate_evidence in self._evidence.items():
            available = set(self._candidate_ids(scenario_id))
            unknown = [item for item in candidate_evidence if item not in available]
            if unknown:
                raise ValueError(f"unknown evidence candidate_id values: {unknown}")
        for scenario_id, groups in self._alternatives.items():
            available = set(self._candidate_ids(scenario_id))
            for candidate_id, alternatives in groups.items():
                if candidate_id not in available:
                    raise ValueError(f"unknown candidate_id: {candidate_id}")
                unknown = [item for item in alternatives if item not in available]
                if unknown:
                    raise ValueError(f"unknown alternative candidate_id values: {unknown}")

    def _scenario(self, scenario_id: str) -> Scenario:
        try:
            return self._scenarios[scenario_id]
        except KeyError as exc:
            raise KeyError(f"unknown scenario_id: {scenario_id}") from exc

    @staticmethod
    def _candidates(scenario: Scenario) -> list[Candidate]:
        return [*scenario.candidate_objects, *scenario.candidate_relations]

    def _candidate_ids(self, scenario_id: str) -> list[str]:
        return [item.candidate_id for item in self._candidates(self._scenario(scenario_id))]

    def _candidate(self, scenario_id: str, candidate_id: str) -> Candidate:
        for candidate in self._candidates(self._scenario(scenario_id)):
            if candidate.candidate_id == candidate_id:
                return candidate
        raise KeyError(f"unknown candidate_id in {scenario_id}: {candidate_id}")

    def scenario(self, scenario_id: str) -> Scenario:
        """Return a detached copy so callers cannot mutate adapter state."""

        return Scenario.from_record(self._scenario(scenario_id).to_record())

    def list_scenarios(self) -> list[dict[str, Any]]:
        return [self._scenario_summary(item) for item in self._scenarios.values()]

    @staticmethod
    def _scenario_summary(scenario: Scenario) -> dict[str, Any]:
        return {
            "scenario_id": scenario.scenario_id,
            "mode": scenario.mode.value,
            "spatial_status": scenario.spatial_status.value,
            "input_version": scenario.input_version,
            "rule_version": scenario.rule_version,
            "profile": scenario.profile,
        }

    @staticmethod
    def _candidate_summary(candidate: Candidate) -> dict[str, Any]:
        record = candidate.to_record()
        summary = {
            "candidate_id": candidate.candidate_id,
            "candidate_kind": candidate.candidate_kind.value,
            "design_status": candidate.design_status.value,
            "confidence": candidate.confidence,
            "proposed_geometry": record.get("proposed_geometry_wkb"),
        }
        if isinstance(candidate, CandidateObject):
            summary["feature_type"] = candidate.feature_type
        else:
            summary["relation_type"] = candidate.relation_type
        return summary

    @staticmethod
    def _extent(candidate: Candidate) -> list[float] | None:
        if not isinstance(candidate, CandidateObject):
            return None
        geometries = [
            geometry
            for geometry in (candidate.original_geometry, candidate.proposed_geometry)
            if geometry is not None and not geometry.is_empty
        ]
        if not geometries:
            return None
        bounds = [geometry.bounds for geometry in geometries]
        return [
            min(item[0] for item in bounds),
            min(item[1] for item in bounds),
            max(item[2] for item in bounds),
            max(item[3] for item in bounds),
        ]

    def issue_payload(self, scenario_id: str, candidate_id: str) -> dict[str, Any]:
        scenario = self._scenario(scenario_id)
        candidate = self._candidate(scenario_id, candidate_id)
        record = candidate.to_record()
        alternative_ids = self._alternatives.get(scenario_id, {}).get(candidate_id, [])
        score = self._scores.get(scenario_id)
        evidence = self._evidence.get(scenario_id, {}).get(candidate_id, [])
        return {
            "scenario": self._scenario_summary(scenario),
            "candidate_id": candidate.candidate_id,
            "candidate_type": (
                "OBJECT" if isinstance(candidate, CandidateObject) else "RELATION"
            ),
            "candidate": _json_copy(record),
            "extent": self._extent(candidate),
            "current_geometry": record.get("original_geometry_wkb"),
            "proposed_geometry": record.get("proposed_geometry_wkb"),
            "alternatives": [
                self._candidate_summary(self._candidate(scenario_id, item))
                for item in alternative_ids
            ],
            "evidence": _json_copy(evidence),
            "constraints": [item.to_record() for item in candidate.constraint_results],
            "score": score.to_record() if score is not None else None,
            "actions": list(QGIS_INTERFACE_ACTIONS),
        }

    def list_issues(self, scenario_id: str) -> list[dict[str, Any]]:
        scenario = self._scenario(scenario_id)
        return [self._candidate_summary(item) for item in self._candidates(scenario)]

    def next_issue(
        self,
        scenario_id: str,
        current_candidate_id: str | None = None,
    ) -> dict[str, Any] | None:
        candidate_ids = self._candidate_ids(scenario_id)
        if not candidate_ids:
            return None
        index = -1 if current_candidate_id is None else candidate_ids.index(current_candidate_id)
        if index + 1 >= len(candidate_ids):
            return None
        return self.issue_payload(scenario_id, candidate_ids[index + 1])

    def previous_issue(
        self,
        scenario_id: str,
        current_candidate_id: str,
    ) -> dict[str, Any] | None:
        candidate_ids = self._candidate_ids(scenario_id)
        index = candidate_ids.index(current_candidate_id)
        if index == 0:
            return None
        return self.issue_payload(scenario_id, candidate_ids[index - 1])

    def build_review_request(
        self,
        scenario_id: str,
        candidate_id: str,
        *,
        action: QgisReviewAction | str,
        actor: str,
        reason: str,
        proposed_changes: Mapping[str, Any] | None = None,
        missing_information: Sequence[str] | None = None,
        responsible_role: str | None = None,
        decision_id: str | None = None,
    ) -> QgisReviewRequest:
        candidate = self._candidate(scenario_id, candidate_id)
        return QgisReviewRequest(
            scenario_id=scenario_id,
            candidate_id=candidate_id,
            action=QgisReviewAction(action),
            actor=actor,
            reason=reason,
            expected_input_version=candidate.input_version,
            expected_rule_version=candidate.rule_version,
            proposed_changes=dict(proposed_changes or {}),
            missing_information=list(missing_information or []),
            responsible_role=responsible_role,
            decision_id=decision_id,
        )


__all__ = [
    "QGIS_INTERFACE_ACTIONS",
    "DesignQgisAdapter",
    "QgisReviewAction",
    "QgisReviewRequest",
]
