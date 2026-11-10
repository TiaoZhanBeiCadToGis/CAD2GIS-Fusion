"""Detailed, evidence-oriented findings for staged design review."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import Enum
from typing import Any

from .stages import AssistedDesignStage, StageContractError, StageReviewReport


class StageFindingSeverity(str, Enum):
    INFO = "INFO"
    WARNING = "WARNING"
    UNVERIFIABLE = "UNVERIFIABLE"
    ERROR = "ERROR"


def _text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise StageContractError("STAGE_FIELD_INVALID", field=field)
    return value.strip()


@dataclass(frozen=True)
class StageFinding:
    code: str
    severity: StageFindingSeverity
    rule_ref: str
    message: str
    suggested_action: str
    blocking: bool
    object_ref: str | None = None
    field_ref: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "code", _text(self.code, "code"))
        try:
            severity = (
                self.severity
                if isinstance(self.severity, StageFindingSeverity)
                else StageFindingSeverity(self.severity)
            )
        except (TypeError, ValueError) as exc:
            raise StageContractError("STAGE_ENUM_INVALID", field="severity") from exc
        object.__setattr__(self, "severity", severity)
        object.__setattr__(self, "rule_ref", _text(self.rule_ref, "rule_ref"))
        object.__setattr__(self, "message", _text(self.message, "message"))
        object.__setattr__(self, "suggested_action", _text(self.suggested_action, "suggested_action"))
        if not isinstance(self.blocking, bool):
            raise StageContractError("STAGE_FIELD_INVALID", field="blocking")
        for field_name in ("object_ref", "field_ref"):
            value = getattr(self, field_name)
            if value is not None:
                object.__setattr__(self, field_name, _text(value, field_name))

    def to_record(self) -> dict[str, object]:
        return {
            "code": self.code,
            "severity": self.severity.value,
            "rule_ref": self.rule_ref,
            "message": self.message,
            "suggested_action": self.suggested_action,
            "blocking": self.blocking,
            "object_ref": self.object_ref,
            "field_ref": self.field_ref,
        }


def build_stage_review_report(
    *,
    stage: AssistedDesignStage | str,
    findings: Sequence[StageFinding],
    metrics: Mapping[str, Any],
    generated_at,
) -> StageReviewReport:
    if not all(isinstance(item, StageFinding) for item in findings):
        raise StageContractError("STAGE_FINDING_INVALID")
    ordered = tuple(
        sorted(
            findings,
            key=lambda item: (
                item.code,
                item.object_ref or "",
                item.field_ref or "",
                item.rule_ref,
            ),
        )
    )
    hard = tuple(sorted({item.code for item in ordered if item.blocking}))
    warnings = tuple(
        sorted({item.code for item in ordered if item.severity is StageFindingSeverity.WARNING})
    )
    unverifiable = tuple(
        sorted(
            {item.code for item in ordered if item.severity is StageFindingSeverity.UNVERIFIABLE}
        )
    )
    report_metrics = {**dict(metrics), "findings": [item.to_record() for item in ordered]}
    return StageReviewReport.create(
        stage=stage,
        hard_failure_codes=hard,
        warning_codes=warnings,
        unverifiable_codes=unverifiable,
        rule_refs=tuple(sorted({item.rule_ref for item in ordered})),
        object_refs=tuple(sorted({item.object_ref for item in ordered if item.object_ref})),
        metrics=report_metrics,
        generated_at=generated_at,
    )


__all__ = ["StageFinding", "StageFindingSeverity", "build_stage_review_report"]
