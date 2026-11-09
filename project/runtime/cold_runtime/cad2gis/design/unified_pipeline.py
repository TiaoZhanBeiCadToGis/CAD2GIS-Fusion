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

from .stages import AssistedDesignStage, StageContractError, StageRun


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
    capabilities: frozenset[AssistedDesignStage]


_ADAPTERS = MappingProxyType(
    {
        "EJA02-MRJ02": _AdapterDescriptor(
            "EJA02_ADAPTER_V1",
            "EJA02-MRJ02",
            frozenset({UnifiedDetailLevel.BASE}),
            "eja02_mvp.yaml",
            frozenset(
                {
                    AssistedDesignStage.INPUT_AUDIT,
                    AssistedDesignStage.DEMAND_NORMALIZATION,
                    AssistedDesignStage.SERVICE_DOMAIN,
                    AssistedDesignStage.PBO_PLANNING,
                    AssistedDesignStage.BPE_AGGREGATION,
                    AssistedDesignStage.LOGICAL_TREE,
                    AssistedDesignStage.ACCESS_AND_PTECH,
                    AssistedDesignStage.CARRIER_ROUTING,
                    AssistedDesignStage.CABLE_CAPACITY,
                    AssistedDesignStage.FINAL_REVIEW,
                }
            ),
        ),
        "HCA02": _AdapterDescriptor(
            "HCA02_ADAPTER_V1",
            "HCA02",
            frozenset({UnifiedDetailLevel.BASE}),
            "hca02_mvp.yaml",
            frozenset(
                {
                    AssistedDesignStage.INPUT_AUDIT,
                    AssistedDesignStage.DEMAND_NORMALIZATION,
                    AssistedDesignStage.PBO_PLANNING,
                }
            ),
        ),
        "HCA03": _AdapterDescriptor(
            "HCA03_ADAPTER_V1",
            "HCA03",
            frozenset({UnifiedDetailLevel.BASE, UnifiedDetailLevel.DETAILED}),
            "hca03_mvp.yaml",
            frozenset(
                {
                    AssistedDesignStage.INPUT_AUDIT,
                    AssistedDesignStage.DEMAND_NORMALIZATION,
                    AssistedDesignStage.PBO_PLANNING,
                    AssistedDesignStage.CARRIER_ROUTING,
                    AssistedDesignStage.SCHEME_SELECTION,
                    AssistedDesignStage.CABLE_CAPACITY,
                    AssistedDesignStage.FIBRE_DRAFT,
                    AssistedDesignStage.FINAL_REVIEW,
                }
            ),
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
        try:
            status = (
                self.status
                if isinstance(self.status, UnifiedCapabilityStatus)
                else UnifiedCapabilityStatus(str(self.status).strip().upper())
            )
        except (TypeError, ValueError) as exc:
            raise StageContractError("STAGE_ENUM_INVALID", field="status") from exc
        object.__setattr__(self, "stage", str(self.stage).strip().upper())
        object.__setattr__(self, "status", status)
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


def _run_native(request: UnifiedDesignRequest, descriptor: _AdapterDescriptor) -> object:
    mvp_config_path = request.config_root / "design" / descriptor.config_filename
    common = {
        "config_root": request.config_root,
        "mvp_config_path": mvp_config_path,
        "generated_at": request.generated_at,
    }
    if request.project_id == "EJA02-MRJ02":
        from .eja02_planner import run_eja02_assisted_design

        return run_eja02_assisted_design(request.scenario, **common)
    if request.project_id == "HCA02":
        from .hca02_planner import run_hca02_assisted_design

        return run_hca02_assisted_design(request.scenario, **common)
    if request.project_id == "HCA03":
        if request.detail_level is UnifiedDetailLevel.DETAILED:
            from .hca03_planner import run_hca03_detailed_assisted_design

            return run_hca03_detailed_assisted_design(request.scenario, **common)
        from .hca03_planner import run_hca03_assisted_design

        return run_hca03_assisted_design(request.scenario, **common)
    raise StageContractError("UNIFIED_PROJECT_UNSUPPORTED", project_id=request.project_id)


def _native_scope(native_result: object) -> tuple[object, tuple[object, ...]]:
    base = getattr(native_result, "base", native_result)
    planner_input = getattr(base, "planner_input", None)
    options = tuple(getattr(native_result, "options", ()))
    if planner_input is None:
        raise StageContractError("UNIFIED_RESULT_SCOPE_MISMATCH", field="planner_input")
    return planner_input, options


def _stage_runs(project_id: str, native_result: object) -> tuple[StageRun, ...]:
    if project_id == "EJA02-MRJ02":
        return tuple(getattr(native_result, "common_stage_runs", ())) + tuple(
            run
            for option in getattr(native_result, "options", ())
            for run in option.stage_runs
        )
    base = getattr(native_result, "base", native_result)
    runs: list[StageRun] = [base.audit.stage_run, base.demand.stage_run]
    runs.extend(option.stage_run for option in base.options)
    if base is native_result:
        return tuple(runs)
    runs.extend(corridor.stage_run for corridor in native_result.corridors)
    for option in native_result.options:
        runs.extend(
            (
                option.scheme.stage_run,
                option.capacity.stage_run,
                option.fibre_draft.stage_run,
                option.final_review.stage_run,
            )
        )
    return tuple(runs)


def _summaries(
    runs: tuple[StageRun, ...],
    descriptor: _AdapterDescriptor,
) -> tuple[tuple[UnifiedStageSummary, ...], Mapping[str, UnifiedCapabilityStatus]]:
    grouped = {stage: [] for stage in AssistedDesignStage}
    for run in runs:
        grouped[run.stage].append(run)
    summaries: list[UnifiedStageSummary] = []
    capability_status: dict[str, UnifiedCapabilityStatus] = {}
    for stage in AssistedDesignStage:
        stage_runs = grouped[stage]
        if stage_runs:
            status = (
                UnifiedCapabilityStatus.COMPLETE
                if any(not run.blocked_reason_codes for run in stage_runs)
                else UnifiedCapabilityStatus.BLOCKED
            )
            summaries.append(
                UnifiedStageSummary(
                    stage=stage.value,
                    status=status,
                    run_count=len(stage_runs),
                    candidate_count=sum(len(run.candidate_ids) for run in stage_runs),
                    blocked_reason_codes=tuple(
                        code for run in stage_runs for code in run.blocked_reason_codes
                    ),
                    business_digests=tuple(run.business_digest for run in stage_runs),
                )
            )
        else:
            status = (
                UnifiedCapabilityStatus.NOT_REACHED
                if stage in descriptor.capabilities
                else UnifiedCapabilityStatus.UNSUPPORTED
            )
        capability_status[stage.value] = status
    return tuple(summaries), MappingProxyType(capability_status)


def run_unified_assisted_design(
    request: UnifiedDesignRequest,
) -> UnifiedAssistedDesignResult:
    """Run a registered project workflow and return a normalized, read-only summary."""

    if not isinstance(request, UnifiedDesignRequest):
        raise StageContractError("UNIFIED_REQUEST_INVALID")
    descriptor = _ADAPTERS[request.project_id]
    if request.detail_level not in descriptor.supported_detail_levels:
        raise StageContractError(
            "UNIFIED_DETAIL_LEVEL_UNSUPPORTED",
            project_id=request.project_id,
            detail_level=request.detail_level.value,
        )
    native_result = _run_native(request, descriptor)
    planner_input, options = _native_scope(native_result)
    if (
        planner_input.scenario_id != request.scenario.scenario_id
        or planner_input.project_id != request.project_id
    ):
        raise StageContractError("UNIFIED_RESULT_SCOPE_MISMATCH")
    runs = _stage_runs(request.project_id, native_result)
    if any(run.input_digest != planner_input.public_digest for run in runs):
        raise StageContractError("UNIFIED_STAGE_INPUT_MISMATCH")
    stage_summaries, capability_status = _summaries(runs, descriptor)
    blockers = tuple(code for run in runs for code in run.blocked_reason_codes)
    return UnifiedAssistedDesignResult(
        request=request,
        adapter_id=descriptor.adapter_id,
        public_digest=planner_input.public_digest,
        stage_summaries=stage_summaries,
        capability_status=capability_status,
        option_count=len(options),
        blocked_reason_codes=blockers,
        construction_grade=False,
        native_result=native_result,
    )


__all__ = [
    "UnifiedAssistedDesignResult",
    "UnifiedCapabilityStatus",
    "UnifiedDesignRequest",
    "UnifiedDetailLevel",
    "UnifiedStageSummary",
    "run_unified_assisted_design",
    "supported_design_projects",
]
