"""Authority boundaries for engineering-rule execution.

Authority is deliberately separate from evidence class, lifecycle, and scope.
The default context is formal so an omitted context cannot activate research or
test-only rules.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from types import MappingProxyType


class RuleAuthorityLevel(str, Enum):
    FORMAL_ENGINEERING = "FORMAL_ENGINEERING"
    RESEARCH_VALIDATED = "RESEARCH_VALIDATED"
    TEST_ONLY = "TEST_ONLY"
    REFERENCE_ONLY = "REFERENCE_ONLY"


class RuleExecutionMode(str, Enum):
    FORMAL = "FORMAL"
    RESEARCH = "RESEARCH"
    SCENARIO = "SCENARIO"


@dataclass(frozen=True)
class RuleExecutionContext:
    mode: RuleExecutionMode = RuleExecutionMode.FORMAL
    profile_id: str | None = None
    project_id: str | None = None
    drawing_id: str | None = None
    scenario_id: str | None = None

    def __post_init__(self) -> None:
        try:
            mode = RuleExecutionMode(self.mode)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"invalid execution mode: {self.mode!r}") from exc
        object.__setattr__(self, "mode", mode)

        for field_name in ("profile_id", "project_id", "drawing_id", "scenario_id"):
            value = getattr(self, field_name)
            if value is None:
                continue
            normalized = str(value).strip()
            if not normalized:
                raise ValueError(f"{field_name} must be nonblank when supplied")
            object.__setattr__(self, field_name, normalized)

        if mode is RuleExecutionMode.SCENARIO and self.scenario_id is None:
            raise ValueError("scenario_id is required in SCENARIO mode")

    def scope_context(self) -> Mapping[str, str]:
        values = {
            key: value
            for key, value in (
                ("PROFILE", self.profile_id),
                ("PROJECT", self.project_id),
                ("DRAWING", self.drawing_id),
                ("SCENARIO", self.scenario_id),
            )
            if value is not None
        }
        return MappingProxyType(values)


_ALLOWED_AUTHORITIES = {
    RuleExecutionMode.FORMAL: frozenset({RuleAuthorityLevel.FORMAL_ENGINEERING}),
    RuleExecutionMode.RESEARCH: frozenset(
        {
            RuleAuthorityLevel.FORMAL_ENGINEERING,
            RuleAuthorityLevel.RESEARCH_VALIDATED,
        }
    ),
    RuleExecutionMode.SCENARIO: frozenset(
        {
            RuleAuthorityLevel.FORMAL_ENGINEERING,
            RuleAuthorityLevel.RESEARCH_VALIDATED,
            RuleAuthorityLevel.TEST_ONLY,
        }
    ),
}


def authority_is_allowed(
    level: RuleAuthorityLevel,
    context: RuleExecutionContext,
) -> bool:
    """Return whether ``level`` may execute in the explicit context."""

    try:
        normalized_level = RuleAuthorityLevel(level)
    except (TypeError, ValueError):
        return False
    return normalized_level in _ALLOWED_AUTHORITIES[context.mode]


def _required_normalized(value: object, field_name: str) -> str:
    normalized = str(value).strip().upper()
    if not normalized:
        raise ValueError(f"{field_name} must be nonblank")
    return normalized


def _normalized_refs(values: tuple[str, ...], field_name: str) -> tuple[str, ...]:
    if not values:
        raise ValueError(f"{field_name} must be nonempty")
    normalized = tuple(
        sorted({_required_normalized(value, field_name) for value in values})
    )
    if not normalized:
        raise ValueError(f"{field_name} must be nonempty")
    return normalized


@dataclass(frozen=True)
class RulePromotionRecord:
    promotion_id: str
    source_rule_ref: str
    promoted_rule_ref: str
    decision: str
    approved_by: str
    approved_role: str
    approved_at: datetime | str
    scope_type: str
    scope_ref: str
    evidence_refs: tuple[str, ...]
    validation_refs: tuple[str, ...]
    notes: str | None = None

    def __post_init__(self) -> None:
        for field_name in (
            "promotion_id",
            "source_rule_ref",
            "promoted_rule_ref",
            "decision",
            "approved_by",
            "approved_role",
            "scope_type",
            "scope_ref",
        ):
            object.__setattr__(
                self,
                field_name,
                _required_normalized(getattr(self, field_name), field_name),
            )
        if self.scope_type not in {"GLOBAL", "PROFILE", "PROJECT", "DRAWING", "SCENARIO"}:
            raise ValueError(f"invalid scope_type: {self.scope_type}")

        timestamp = self.approved_at
        if isinstance(timestamp, str):
            try:
                timestamp = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
            except ValueError as exc:
                raise ValueError("approved_at must be ISO-8601") from exc
        if not isinstance(timestamp, datetime) or timestamp.tzinfo is None:
            raise ValueError("approved_at must include timezone information")
        object.__setattr__(self, "approved_at", timestamp)
        object.__setattr__(
            self,
            "evidence_refs",
            _normalized_refs(tuple(self.evidence_refs), "evidence_refs"),
        )
        object.__setattr__(
            self,
            "validation_refs",
            _normalized_refs(tuple(self.validation_refs), "validation_refs"),
        )
        if self.notes is not None:
            notes = str(self.notes).strip()
            object.__setattr__(self, "notes", notes or None)

    def to_dict(self) -> dict[str, object]:
        return {
            "promotion_id": self.promotion_id,
            "source_rule_ref": self.source_rule_ref,
            "promoted_rule_ref": self.promoted_rule_ref,
            "decision": self.decision,
            "approved_by": self.approved_by,
            "approved_role": self.approved_role,
            "approved_at": self.approved_at.isoformat(),
            "scope_type": self.scope_type,
            "scope_ref": self.scope_ref,
            "evidence_refs": list(self.evidence_refs),
            "validation_refs": list(self.validation_refs),
            "notes": self.notes,
        }


__all__ = [
    "RuleAuthorityLevel",
    "RuleExecutionContext",
    "RuleExecutionMode",
    "RulePromotionRecord",
    "authority_is_allowed",
]
