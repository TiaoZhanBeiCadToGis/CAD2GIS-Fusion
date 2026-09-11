"""Append-only, revision-checked human decisions for one review run."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping


ALLOWED_DECISIONS = frozenset(
    {"CONFIRMED", "FALSE_POSITIVE", "RESOLVED", "NEEDS_INFORMATION"}
)


@dataclass(frozen=True)
class ReviewDecision:
    revision: int
    review_run_id: str
    finding_id: str
    decision: str
    actor: str
    reason: str
    decided_at: str

    @classmethod
    def create(
        cls,
        *,
        revision: int,
        review_run_id: str,
        finding_id: str,
        decision: str,
        actor: str,
        reason: str,
    ) -> "ReviewDecision":
        return cls(
            revision=revision,
            review_run_id=_text(review_run_id, "review_run_id"),
            finding_id=_text(finding_id, "finding_id"),
            decision=_text(decision, "decision").upper(),
            actor=_text(actor, "actor"),
            reason=_text(reason, "reason"),
            decided_at=datetime.now(timezone.utc).isoformat(),
        )

    def to_record(self) -> dict[str, Any]:
        return dict(self.__dict__)

    @classmethod
    def from_record(cls, record: Mapping[str, Any]) -> "ReviewDecision":
        return cls(
            revision=int(record["revision"]),
            review_run_id=_text(record["review_run_id"], "review_run_id"),
            finding_id=_text(record["finding_id"], "finding_id"),
            decision=_text(record["decision"], "decision"),
            actor=_text(record["actor"], "actor"),
            reason=_text(record["reason"], "reason"),
            decided_at=_text(record["decided_at"], "decided_at"),
        )


def _text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be non-empty")
    return value.strip()
