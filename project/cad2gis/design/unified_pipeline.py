"""Unified, read-only facade for project-scoped assisted-design workflows."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from types import MappingProxyType

from cad2gis.survey_scenarios import ProjectedSurveyScenario

from .stages import StageContractError


class UnifiedDetailLevel(str, Enum):
    BASE = "BASE"
    DETAILED = "DETAILED"


class UnifiedCapabilityStatus(str, Enum):
    COMPLETE = "COMPLETE"
    BLOCKED = "BLOCKED"
    NOT_REACHED = "NOT_REACHED"
    UNSUPPORTED = "UNSUPPORTED"


@dataclass(frozen=True)
class _AdapterDescriptor:
    adapter_id: str
    project_id: str
    supported_detail_levels: frozenset[UnifiedDetailLevel]
    config_filename: str


_ADAPTERS = MappingProxyType(
    {
        "EJA02-MRJ02": _AdapterDescriptor(
            "EJA02_ADAPTER_V1",
            "EJA02-MRJ02",
            frozenset({UnifiedDetailLevel.BASE}),
            "eja02_mvp.yaml",
        ),
        "HCA02": _AdapterDescriptor(
            "HCA02_ADAPTER_V1",
            "HCA02",
            frozenset({UnifiedDetailLevel.BASE}),
            "hca02_mvp.yaml",
        ),
        "HCA03": _AdapterDescriptor(
            "HCA03_ADAPTER_V1",
            "HCA03",
            frozenset({UnifiedDetailLevel.BASE, UnifiedDetailLevel.DETAILED}),
            "hca03_mvp.yaml",
        ),
    }
)


def supported_design_projects() -> tuple[str, ...]:
    """Return the explicit, stable project adapter order."""

    return tuple(_ADAPTERS)


def _sha256(value: object, field_name: str) -> str:
    normalized = str(value).strip().upper()
    if not re.fullmatch(r"[0-9A-F]{64}", normalized):
        raise StageContractError("STAGE_DIGEST_INVALID", field=field_name)
    return normalized


@dataclass(frozen=True)
class UnifiedDesignRequest:
    project_id: str
    scenario: ProjectedSurveyScenario
    config_root: Path
    generated_at: datetime
    detail_level: UnifiedDetailLevel | str = UnifiedDetailLevel.BASE

    def __post_init__(self) -> None:
        project_id = str(self.project_id).strip().upper()
        if project_id not in _ADAPTERS:
            raise StageContractError("UNIFIED_PROJECT_UNSUPPORTED", project_id=project_id)
        if not isinstance(self.scenario, ProjectedSurveyScenario):
            raise StageContractError("UNIFIED_SCENARIO_INVALID")
        if (
            not isinstance(self.generated_at, datetime)
            or self.generated_at.tzinfo is None
            or self.generated_at.utcoffset() is None
        ):
            raise StageContractError("STAGE_TIMEZONE_REQUIRED", field="generated_at")
        try:
            detail_level = (
                self.detail_level
                if isinstance(self.detail_level, UnifiedDetailLevel)
                else UnifiedDetailLevel(str(self.detail_level).strip().upper())
            )
        except (TypeError, ValueError) as exc:
            raise StageContractError(
                "UNIFIED_DETAIL_LEVEL_INVALID", detail_level=self.detail_level
            ) from exc
        object.__setattr__(self, "project_id", project_id)
        object.__setattr__(self, "config_root", Path(self.config_root))
        object.__setattr__(self, "detail_level", detail_level)


@dataclass(frozen=True)
class UnifiedStageSummary:
    stage: str
    status: UnifiedCapabilityStatus
    run_count: int
    candidate_count: int
    blocked_reason_codes: tuple[str, ...]
    business_digests: tuple[str, ...]

    def __post_init__(self) -> None:
        if not str(self.stage).strip():
            raise StageContractError("STAGE_FIELD_INVALID", field="stage")
        if self.run_count < 0 or self.candidate_count < 0:
            raise StageContractError("STAGE_FIELD_INVALID", field="count")
        object.__setattr__(self, "stage", str(self.stage).strip().upper())
        object.__setattr__(
            self, "blocked_reason_codes", tuple(sorted(set(self.blocked_reason_codes)))
        )
        object.__setattr__(
            self,
            "business_digests",
            tuple(
                sorted(
                    _sha256(value, "business_digests")
                    for value in self.business_digests
                )
            ),
        )

    def to_record(self) -> dict[str, object]:
        return {
            "stage": self.stage,
            "status": self.status.value,
            "run_count": self.run_count,
            "candidate_count": self.candidate_count,
            "blocked_reason_codes": list(self.blocked_reason_codes),
            "business_digests": list(self.business_digests),
        }


@dataclass(frozen=True)
class UnifiedAssistedDesignResult:
    request: UnifiedDesignRequest
    adapter_id: str
    public_digest: str
    stage_summaries: tuple[UnifiedStageSummary, ...]
    capability_status: Mapping[str, UnifiedCapabilityStatus]
    option_count: int
    blocked_reason_codes: tuple[str, ...]
    construction_grade: bool
    native_result: object = field(repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.option_count < 0:
            raise StageContractError("STAGE_FIELD_INVALID", field="option_count")
        if self.construction_grade:
            raise StageContractError("CONSTRUCTION_GRADE_FORBIDDEN")
        descriptor = _ADAPTERS[self.request.project_id]
        if self.adapter_id != descriptor.adapter_id:
            raise StageContractError("UNIFIED_RESULT_SCOPE_MISMATCH", field="adapter_id")
        object.__setattr__(
            self, "public_digest", _sha256(self.public_digest, "public_digest")
        )
        try:
            capabilities = {
                str(key).strip().upper(): (
                    value
                    if isinstance(value, UnifiedCapabilityStatus)
                    else UnifiedCapabilityStatus(value)
                )
                for key, value in sorted(self.capability_status.items())
            }
        except (TypeError, ValueError) as exc:
            raise StageContractError("STAGE_ENUM_INVALID", field="capability_status") from exc
        object.__setattr__(self, "capability_status", MappingProxyType(capabilities))
        object.__setattr__(
            self,
            "blocked_reason_codes",
            tuple(sorted(set(self.blocked_reason_codes))),
        )

    def to_record(self) -> dict[str, object]:
        """Return a JSON-safe summary without native layers or truth handles."""

        return {
            "project_id": self.request.project_id,
            "scenario_id": self.request.scenario.scenario_id,
            "adapter_id": self.adapter_id,
            "detail_level": self.request.detail_level.value,
            "public_digest": self.public_digest,
            "stage_summaries": [item.to_record() for item in self.stage_summaries],
            "capability_status": {
                key: value.value for key, value in self.capability_status.items()
            },
            "option_count": self.option_count,
            "blocked_reason_codes": list(self.blocked_reason_codes),
            "construction_grade": False,
        }


__all__ = [
    "UnifiedAssistedDesignResult",
    "UnifiedCapabilityStatus",
    "UnifiedDesignRequest",
    "UnifiedDetailLevel",
    "UnifiedStageSummary",
    "supported_design_projects",
]
