"""Pure-Python view model for the FiberWeave engineering workbench."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Callable, Mapping, Sequence

from cad2gis.design.engineering_workspace_review import (
    EngineeringReviewPreview,
    EngineeringReviewSession,
)
from cad2gis.design.engineering_workspace_versioning import (
    create_engineering_draft,
)
from cad2gis.design.models import CandidateObject, CandidateRelation
from cad2gis.design.review import ReviewError


Candidate = CandidateObject | CandidateRelation


def _copy(value):
    return json.loads(
        json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)
    )


class EngineeringWorkspaceSession:
    """Orchestrate durable review commands without any desktop UI dependency."""

    def __init__(self) -> None:
        self._review: EngineeringReviewSession | None = None
        self._option_key: str | None = None
        self._candidate_id: str | None = None
        self._pending_preview: EngineeringReviewPreview | None = None

    @property
    def loaded(self) -> bool:
        return self._review is not None

    @property
    def has_pending_preview(self) -> bool:
        return self._pending_preview is not None

    def _required(self) -> EngineeringReviewSession:
        if self._review is None:
            raise ValueError("No engineering workspace is loaded")
        return self._review

    def load(
        self,
        path: str | Path,
        *,
        confirm_discard: Callable[[], bool] | None = None,
    ) -> bool:
        replacement = EngineeringReviewSession.open(path)
        if self.has_pending_preview and (
            confirm_discard is None or not confirm_discard()
        ):
            return False
        self._review = replacement
        summary = replacement.summary()
        selected = summary.get("selected_option_key")
        self._option_key = (
            str(selected)
            if isinstance(selected, str) and selected in replacement.options()
            else replacement.options()[0]
        )
        replacement.select_option(self._option_key)
        candidates = self.candidates()
        self._candidate_id = candidates[0]["candidate_id"] if candidates else None
        self._pending_preview = None
        return True

    def close(
        self, *, confirm_discard: Callable[[], bool] | None = None
    ) -> bool:
        if self.has_pending_preview and (
            confirm_discard is None or not confirm_discard()
        ):
            return False
        self.__init__()
        return True

    def overview(self) -> dict[str, object]:
        review = self._required()
        summary = review.summary()
        manifest = review.workspace.manifest
        return _copy(
            {
                "workspace_id": review.workspace.workspace_id,
                "project_id": review.workspace.project_id,
                "scenario_id": review.workspace.scenario_id,
                "workspace_state": summary["workspace_state"],
                "publication_status": "NOT_PUBLISHED",
                "construction_grade": False,
                "source_read_only": True,
                "source_fingerprint": manifest["files"][
                    "facts/source_facts.gpkg"
                ],
                "business_digest": review.workspace.business_digest,
                "selected_option_key": self._option_key,
                "warnings": summary["warnings"],
                "hard_block_count": sum(
                    len(option.scorecard.get("hard_failure_codes", []))
                    + len(option.scorecard.get("hard_unverifiable_codes", []))
                    for option in review.workspace.options
                ),
            }
        )

    def options(self) -> list[dict[str, object]]:
        review = self._required()
        records = []
        for option in review.workspace.options:
            scorecard = option.scorecard
            metrics = {
                str(metric["code"]): {
                    "status": metric["status"],
                    "raw_value": metric["raw_value"],
                    "normalized_value": metric["normalized_value"],
                    "unavailable_code": metric["unavailable_code"],
                }
                for metric in scorecard.get("metrics", [])
            }
            records.append(
                {
                    "option_key": option.option_key,
                    "selected": option.option_key == self._option_key,
                    "rank": scorecard.get("rank"),
                    "score": scorecard.get("total_score"),
                    "engineering_eligible": scorecard.get(
                        "engineering_eligible", False
                    ),
                    "approval_ready": scorecard.get("approval_ready", False),
                    "hard_failure_codes": scorecard.get(
                        "hard_failure_codes", []
                    ),
                    "hard_unverifiable_codes": scorecard.get(
                        "hard_unverifiable_codes", []
                    ),
                    "warning_codes": scorecard.get("warning_codes", []),
                    "unavailable_codes": scorecard.get("unavailable_codes", []),
                    "metrics": metrics,
                }
            )
        return _copy(records)

    def select_option(self, option_key: str) -> list[dict[str, object]]:
        review = self._required()
        review.select_option(option_key)
        self._option_key = option_key
        candidates = self.candidates()
        self._candidate_id = candidates[0]["candidate_id"] if candidates else None
        self._pending_preview = None
        return candidates

    def _scenario(self):
        if self._option_key is None:
            raise ValueError("No engineering option is selected")
        return self._required().scenario(self._option_key)

    def _candidate(self) -> Candidate:
        if self._candidate_id is None:
            raise ValueError("No candidate is selected")
        scenario = self._scenario()
        matches = [
            item
            for item in [*scenario.candidate_objects, *scenario.candidate_relations]
            if item.candidate_id == self._candidate_id
        ]
        if len(matches) != 1:
            raise ValueError("Selected candidate is unavailable")
        return matches[0]

    def candidates(self) -> list[dict[str, object]]:
        if self._option_key is None:
            return []
        scenario = self._scenario()
        rows = []
        for candidate in [*scenario.candidate_objects, *scenario.candidate_relations]:
            rows.append(
                {
                    "option_key": self._option_key,
                    "candidate_id": candidate.candidate_id,
                    "candidate_type": (
                        "OBJECT" if isinstance(candidate, CandidateObject) else "RELATION"
                    ),
                    "feature_type": (
                        candidate.feature_type
                        if isinstance(candidate, CandidateObject)
                        else candidate.relation_type
                    ),
                    "design_status": candidate.design_status.value,
                    "evidence_status": candidate.attributes.get(
                        "evidence_status", "UNSPECIFIED"
                    ),
                    "geometry_status": candidate.attributes.get(
                        "geometry_status", "NOT_APPLICABLE"
                    ),
                    "selected": candidate.candidate_id == self._candidate_id,
                }
            )
        return _copy(sorted(rows, key=lambda item: item["candidate_id"]))

    def select_candidate(self, candidate_id: str) -> dict[str, object]:
        available = {item["candidate_id"] for item in self.candidates()}
        if candidate_id not in available:
            raise ValueError("Unknown candidate in selected option")
        self._candidate_id = candidate_id
        self._pending_preview = None
        return self.payload()

    def premise_assignments(
        self, premise_id: str | None = None
    ) -> list[dict[str, str]]:
        """Return option-scoped logical service links without route claims."""

        if self._option_key is None:
            return []
        requested = None if premise_id is None else str(premise_id).strip()
        rows = []
        for relation in self._scenario().candidate_relations:
            target = str(relation.target_object_id)
            normalized = target.removeprefix("IMB:")
            if requested is not None and normalized != requested:
                continue
            rows.append(
                {
                    "premise_id": normalized,
                    "box_candidate_id": str(relation.source_object_id),
                    "relation_candidate_id": relation.candidate_id,
                    "relation_type": relation.relation_type,
                }
            )
        return _copy(
            sorted(
                rows,
                key=lambda item: (
                    item["premise_id"],
                    item["box_candidate_id"],
                    item["relation_candidate_id"],
                ),
            )
        )

    def _workspace_option(self):
        return next(
            option
            for option in self._required().workspace.options
            if option.option_key == self._option_key
        )

    def _evidence_groups(self, candidate: Candidate) -> dict[str, list[object]]:
        option = self._workspace_option()
        source_facts: list[object] = list(candidate.source_objects)
        rule_derivations: list[object] = [
            candidate.generation_rule,
            candidate.rule_version,
            *[item.rule_id for item in candidate.constraint_results],
        ]
        assumptions: list[object] = list(
            option.engineering_snapshot.get("missing_input_codes", [])
        )
        if candidate.attributes.get("evidence_status") == "ASSUMPTION_GATED":
            assumptions.append("ASSUMPTION_GATED")
        unknown: list[object] = []
        if candidate.attributes.get("geometry_status") == "GEOMETRY_UNAVAILABLE":
            unknown.append("GEOMETRY_UNAVAILABLE")
        unknown.extend(option.scorecard.get("hard_unverifiable_codes", []))
        return {
            "SOURCE_FACT": source_facts,
            "RULE_DERIVATION": rule_derivations,
            "DESIGN_ASSUMPTION": assumptions,
            "UNKNOWN_OR_CONFIRM": unknown,
        }

    def payload(self) -> dict[str, object] | None:
        if self._candidate_id is None:
            return None
        review = self._required()
        candidate = self._candidate()
        record = candidate.to_record()
        geometry_available = (
            isinstance(candidate, CandidateObject)
            and candidate.attributes.get("geometry_status") != "GEOMETRY_UNAVAILABLE"
            and (
                candidate.proposed_geometry is not None
                or candidate.original_geometry is not None
            )
        )
        if not review.workspace.map_allowed:
            map_allowed = False
            map_block_reason = "WORKSPACE_CRS_UNAVAILABLE"
        elif not geometry_available:
            map_allowed = False
            map_block_reason = "GEOMETRY_UNAVAILABLE"
        else:
            map_allowed = True
            map_block_reason = None
        option = self._workspace_option()
        return _copy(
            {
                "candidate_key": {
                    "option_key": self._option_key,
                    "candidate_id": candidate.candidate_id,
                },
                "candidate": record,
                "evidence_groups": self._evidence_groups(candidate),
                "scorecard": dict(option.scorecard),
                "map_allowed": map_allowed,
                "map_block_reason": map_block_reason,
                "output_crs": review.workspace.output_crs,
                "publication_status": "NOT_PUBLISHED",
                "construction_grade": False,
                "source_read_only": True,
                "revision": review.summary()["revisions"][self._option_key],
                "actions": ["ACCEPT", "REJECT", "NEEDS_INFORMATION", "UNDO"],
            }
        )

    def layer_specs(self) -> list[dict[str, object]]:
        review = self._required()
        if self._option_key is None:
            raise ValueError("No engineering option is selected")
        escaped = self._option_key.replace("'", "''")
        specs = [
            {
                "key": "source_imb",
                "role": "SOURCE_FACTS",
                "path": str(review.workspace.source_gpkg),
                "layer_name": "IMB",
                "read_only": True,
                "map_allowed": review.workspace.map_allowed,
            }
        ]
        for layer in (
            "candidate_boxes",
            "candidate_routes",
            "candidate_assignments",
            "candidate_issues",
        ):
            specs.append(
                {
                    "key": layer,
                    "role": "CANDIDATE",
                    "path": str(review.workspace.candidate_gpkg),
                    "layer_name": layer,
                    "subset_filter": f"option_key = '{escaped}'",
                    "read_only": True,
                    "map_allowed": review.workspace.map_allowed,
                }
            )
        return _copy(specs)

    def preview_action(
        self,
        action: str,
        *,
        actor: str,
        reason: str,
        missing_information: Sequence[str] = (),
        responsible_role: str | None = None,
    ) -> EngineeringReviewPreview:
        if self._option_key is None or self._candidate_id is None:
            raise ValueError("Select an option and candidate first")
        preview = self._required().preview_decision(
            self._option_key,
            self._candidate_id,
            action,
            actor=actor,
            reason=reason,
            missing_information=missing_information,
            responsible_role=responsible_role,
        )
        self._pending_preview = preview
        return preview

    def apply_action(
        self, preview: EngineeringReviewPreview | None = None
    ) -> dict[str, object]:
        proposed = preview or self._pending_preview
        if proposed is None:
            raise ReviewError("No pending preview", code="REVIEW_PREVIEW_REQUIRED")
        transaction = self._required().apply_decision(proposed)
        self._pending_preview = None
        return _copy(transaction)

    def discard_preview(self) -> None:
        self._pending_preview = None

    def undo(self, *, actor: str, reason: str) -> dict[str, object]:
        if self._option_key is None:
            raise ValueError("No engineering option is selected")
        undoable = self._required().summary()["undoable_decisions"][
            self._option_key
        ]
        if not isinstance(undoable, Mapping):
            raise ReviewError("No active decision to undo", code="REVIEW_STATE_CONFLICT")
        transaction = self._required().undo_decision(
            self._option_key,
            str(undoable["candidate_id"]),
            str(undoable["decision_id"]),
            actor=actor,
            reason=reason,
        )
        self._candidate_id = str(undoable["candidate_id"])
        self._pending_preview = None
        return _copy(transaction)

    def create_draft(
        self, selected_candidate_ids: Sequence[str], *, actor: str
    ) -> dict[str, object]:
        draft = create_engineering_draft(
            self._required(), selected_candidate_ids, actor=actor
        )
        return _copy({**dict(draft.manifest), "draft_path": str(draft.path)})

