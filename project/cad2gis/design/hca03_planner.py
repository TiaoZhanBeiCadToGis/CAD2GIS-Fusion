"""HCA03 public-input audit and planned-building demand contract."""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from numbers import Real
from pathlib import Path
from types import MappingProxyType
from typing import Any

import geopandas as gpd
import pandas as pd
from scripts.freeze_design_input import BUSINESS_LAYERS

from cad2gis.survey_scenarios import EvidenceRecord, ProjectedSurveyScenario
from cad2gis.survey_scenarios.projection import _canonical_frame

from .rule_authority import RuleExecutionMode
from .stage_review import StageFinding, StageFindingSeverity, build_stage_review_report
from .stages import (
    AssistedDesignStage,
    StageContractError,
    StageReviewReport,
    StageRun,
    stable_candidate_id,
)

_EMPTY_DIGEST = hashlib.sha256(b"").hexdigest().upper()
_FORBIDDEN_SOURCE_ROLES = frozenset({"HIDDEN_TRUTH", "GROUND_TRUTH", "FULL_DESIGN_TRUTH"})
_HANDLED_AUDIT_CODES = frozenset(
    {
        "DEMAND_FIELD_MISSING",
        "DEMAND_VALUE_INVALID",
        "DEMAND_NOT_CONSERVED",
        "HCA03_DEMAND_TOTAL_MISMATCH",
        "HCA03_FROZEN_BASELINE_MISMATCH",
        "HCA03_INCREMENTAL_BASELINE_MISMATCH",
    }
)


class Hca03Cohort(str, Enum):
    FROZEN = "FROZEN"
    TARGET = "TARGET"


def _present(value: object) -> bool:
    if value is None:
        return False
    try:
        if bool(pd.isna(value)):
            return False
    except (TypeError, ValueError):
        pass
    return bool(str(value).strip()) if isinstance(value, str) else True


def _normalized(value: object) -> str:
    return str(value).strip().upper() if _present(value) else ""


def _optional_text(value: object) -> str | None:
    return str(value).strip() if _present(value) else None


def _optional_int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, Real):
        return None
    number = float(value)
    return int(number) if math.isfinite(number) and number >= 0 and number.is_integer() else None


def _digest(payload: Mapping[str, Any]) -> str:
    encoded = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest().upper()


def _public_digest(layers: Mapping[str, gpd.GeoDataFrame], metadata: Mapping[str, Any]) -> str:
    return _digest(
        {**dict(metadata), "layers": {layer: _canonical_frame(layers[layer]) for layer in BUSINESS_LAYERS}}
    )


def _finding(
    code: str,
    *,
    rule_ref: str,
    message: str,
    action: str,
    severity: StageFindingSeverity = StageFindingSeverity.ERROR,
    blocking: bool = True,
    object_ref: str | None = None,
    field_ref: str | None = None,
) -> StageFinding:
    return StageFinding(
        code=code,
        severity=severity,
        rule_ref=rule_ref,
        message=message,
        suggested_action=action,
        blocking=blocking,
        object_ref=object_ref,
        field_ref=field_ref,
    )


@dataclass(frozen=True)
class Hca03PlannerInput:
    scenario_id: str
    profile_id: str
    project_id: str
    execution_mode: RuleExecutionMode
    public_layers: Mapping[str, gpd.GeoDataFrame]
    evidence: tuple[EvidenceRecord, ...]
    masked_fields: tuple[str, ...]
    public_source_roles: tuple[str, ...]
    public_digest: str

    @classmethod
    def from_scenario(
        cls,
        scenario: ProjectedSurveyScenario,
        *,
        project_id: str,
        execution_mode: RuleExecutionMode | str,
        public_source_roles: tuple[str, ...] = ("SURVEY_INPUT",),
    ) -> Hca03PlannerInput:
        if not isinstance(scenario, ProjectedSurveyScenario):
            raise StageContractError("HCA03_INPUT_INVALID")
        try:
            mode = (
                execution_mode
                if isinstance(execution_mode, RuleExecutionMode)
                else RuleExecutionMode(execution_mode)
            )
        except (TypeError, ValueError) as exc:
            raise StageContractError("STAGE_ENUM_INVALID", field="execution_mode") from exc
        roles = tuple(sorted({_normalized(item) for item in public_source_roles if _normalized(item)}))
        layers = MappingProxyType(
            {layer: scenario.public_layers[layer].copy(deep=True) for layer in BUSINESS_LAYERS}
        )
        metadata = {
            "scenario_id": scenario.scenario_id,
            "profile_id": scenario.profile_id,
            "project_id": str(project_id).strip(),
            "execution_mode": mode.value,
            "masked_fields": sorted(scenario.masked_fields),
            "public_source_roles": list(roles),
        }
        return cls(
            scenario_id=scenario.scenario_id,
            profile_id=scenario.profile_id,
            project_id=metadata["project_id"],
            execution_mode=mode,
            public_layers=layers,
            evidence=tuple(scenario.evidence),
            masked_fields=tuple(sorted(scenario.masked_fields)),
            public_source_roles=roles,
            public_digest=_public_digest(layers, metadata),
        )


@dataclass(frozen=True)
class Hca03Demand:
    demand_id: str
    premise_id: str
    cohort: Hca03Cohort
    residential_demand: int | None
    commercial_demand: int | None
    total_demand: int | None
    building_type: str | None
    floor_count: int | None
    vertical_riser_state: str | None
    surveyed_access_mode: str | None
    source_status: str
    unknown_fields: tuple[str, ...]


@dataclass(frozen=True)
class Hca03InputAuditResult:
    stage_run: StageRun
    report: StageReviewReport
    findings: tuple[StageFinding, ...]


@dataclass(frozen=True)
class Hca03DemandResult:
    stage_run: StageRun
    report: StageReviewReport
    findings: tuple[StageFinding, ...]
    all_demands: tuple[Hca03Demand, ...]
    frozen_demands: tuple[Hca03Demand, ...]
    target_demands: tuple[Hca03Demand, ...]


@dataclass(frozen=True)
class Hca03AssistedDesignResult:
    planner_input: Hca03PlannerInput
    audit: Hca03InputAuditResult
    demand: Hca03DemandResult
    options: tuple[object, ...]
    summary: Mapping[str, object]


@dataclass(frozen=True)
class Hca03DualTrackResult:
    assisted_design: Hca03AssistedDesignResult
    review: object
    summary: Mapping[str, object]


@dataclass(frozen=True)
class Hca03DetailedOptionResult:
    option_key: str
    corridor: object
    scheme: object
    capacity: object
    fibre_draft: object
    final_review: object


@dataclass(frozen=True)
class Hca03DetailedDesignResult:
    base: Hca03AssistedDesignResult
    corridors: tuple[object, ...]
    options: tuple[Hca03DetailedOptionResult, ...]
    summary: Mapping[str, object]


def _demand_summary(imb: gpd.GeoDataFrame, findings: list[StageFinding]) -> dict[str, int]:
    totals = {
        "demand_total": 0,
        "frozen_count": 0,
        "frozen_demand": 0,
        "target_count": 0,
        "target_demand": 0,
    }
    required = ("NB_LOC_RES", "NB_LOC_PRO", "NB_LOC_TOT")
    if not set(required).issubset(imb.columns):
        findings.append(
            _finding(
                "DEMAND_FIELD_MISSING",
                rule_ref="SHARED-CAPACITY-CONSERVATION-001",
                message="Required demand fields are missing.",
                action="Complete residential, commercial and total demand.",
                field_ref="IMB.DEMAND",
            )
        )
        return totals
    if "STATUT" not in imb.columns:
        findings.append(
            _finding(
                "COHORT_STATUS_INVALID",
                rule_ref="MRC-HCA03-INCREMENTAL-001",
                message="IMB status is required for the public cohort.",
                action="Confirm building status without inferring NR semantics.",
                field_ref="IMB.STATUT",
            )
        )
        return totals
    invalid_statuses = sorted({_normalized(value) for value in imb["STATUT"]} - {"DEPLOYE", "EN PROJET"})
    if invalid_statuses:
        findings.append(
            _finding(
                "COHORT_STATUS_INVALID",
                rule_ref="MRC-HCA03-INCREMENTAL-001",
                message="One or more IMB statuses do not map to the HCA03 cohorts.",
                action="Confirm the source status.",
                field_ref="IMB.STATUT",
            )
        )
    for index, row in imb.iterrows():
        status = _normalized(row.get("STATUT"))
        if status == "DEPLOYE":
            totals["frozen_count"] += 1
        elif status == "EN PROJET":
            totals["target_count"] += 1
        values = [_optional_int(row.get(field)) for field in required]
        if any(value is None for value in values):
            findings.append(
                _finding(
                    "DEMAND_VALUE_INVALID",
                    rule_ref="SHARED-CAPACITY-CONSERVATION-001",
                    message="Demand contains an unknown, negative or non-integer value.",
                    action="Confirm demand without substituting zero.",
                    object_ref=f"IMB:{row.get('CODE') or index}",
                    field_ref="IMB.DEMAND",
                )
            )
            continue
        residential, commercial, total = values
        assert residential is not None and commercial is not None and total is not None
        if residential + commercial != total:
            findings.append(
                _finding(
                    "DEMAND_NOT_CONSERVED",
                    rule_ref="SHARED-CAPACITY-CONSERVATION-001",
                    message="Residential plus commercial demand differs from total demand.",
                    action="Reconcile demand components.",
                    object_ref=f"IMB:{row.get('CODE') or index}",
                    field_ref="IMB.DEMAND",
                )
            )
        totals["demand_total"] += total
        if status == "DEPLOYE":
            totals["frozen_demand"] += total
        elif status == "EN PROJET":
            totals["target_demand"] += total
    return totals


def audit_hca03_input(
    planner_input: Hca03PlannerInput,
    *,
    rule_digest: str,
    generated_at: datetime,
) -> Hca03InputAuditResult:
    if not isinstance(planner_input, Hca03PlannerInput):
        raise StageContractError("HCA03_INPUT_INVALID")
    findings: list[StageFinding] = []
    if planner_input.project_id != "HCA03":
        findings.append(
            _finding(
                "PROJECT_SCOPE_INVALID",
                rule_ref="HCA03-PROJECT-SCOPE",
                message="Planner input is outside HCA03.",
                action="Select the HCA03 project scope.",
            )
        )
    if planner_input.execution_mode is not RuleExecutionMode.SCENARIO:
        findings.append(
            _finding(
                "EXECUTION_MODE_NOT_ALLOWED",
                rule_ref="HCA03-SCENARIO-MODE-GATE",
                message="HCA03 MVP rules require explicit scenario mode.",
                action="Use the hca03_mvp_v1 scenario context.",
            )
        )
    if set(planner_input.public_source_roles) & _FORBIDDEN_SOURCE_ROLES:
        findings.append(
            _finding(
                "HIDDEN_TRUTH_LEAK_DETECTED",
                rule_ref="SAFETY-HIDDEN-TRUTH-001",
                message="Public planning input declares a hidden-truth role.",
                action="Rebuild from the isolated public projection.",
                field_ref="public_source_roles",
            )
        )
    for layer in ("ZPM", "ZNRO"):
        if not planner_input.public_layers[layer].empty:
            findings.append(
                _finding(
                    "HIDDEN_TRUTH_LEAK_DETECTED",
                    rule_ref="SAFETY-HIDDEN-TRUTH-001",
                    message=f"Designed boundary layer {layer} is public.",
                    action="Keep designed boundaries in the isolated evaluation side.",
                    object_ref=layer,
                )
            )
    site = planner_input.public_layers["SITE"]
    imb = planner_input.public_layers["IMB"]
    if len(site) != 1 or "TYPE" not in site.columns or _normalized(site.iloc[0].get("TYPE")) != "PM":
        findings.append(
            _finding(
                "ROOT_SITE_NOT_UNIQUE",
                rule_ref="MRC-HCA03-INCREMENTAL-001",
                message="HCA03 requires one public PM root.",
                action="Resolve the PM root before design.",
                object_ref="SITE",
            )
        )
    if len(imb) != 105:
        findings.append(
            _finding(
                "IMB_COUNT_MISMATCH",
                rule_ref="HCA03-INPUT-BASELINE",
                message="HCA03 public input must contain 105 buildings.",
                action="Reconcile the survey inventory.",
                object_ref="IMB",
            )
        )
    if "CODE" not in imb.columns or imb["CODE"].isna().any() or imb["CODE"].duplicated().any():
        findings.append(
            _finding(
                "IMB_CODE_INVALID",
                rule_ref="HCA03-INPUT-IDENTITY",
                message="Building identifiers are missing or duplicated.",
                action="Resolve stable survey identifiers.",
                field_ref="IMB.CODE",
            )
        )
    if any(row.geometry is None or row.geometry.is_empty for _, row in imb.iterrows()):
        findings.append(
            _finding(
                "IMB_GEOMETRY_MISSING",
                rule_ref="HCA03-INPUT-GEOMETRY",
                message="One or more buildings lack geometry.",
                action="Capture or confirm building positions.",
                field_ref="IMB.geometry",
            )
        )
    if "BPE_CODE" in imb.columns and any(_present(value) for value in imb["BPE_CODE"]):
        findings.append(
            _finding(
                "ANSWER_FIELD_NOT_MASKED",
                rule_ref="MRC-BPE-CODE-MASK-001",
                message="IMB.BPE_CODE contains designed assignment values.",
                action="Mask BPE_CODE before planning.",
                field_ref="IMB.BPE_CODE",
            )
        )
    if "IMB.BPE_CODE" not in planner_input.masked_fields:
        findings.append(
            _finding(
                "ANSWER_FIELD_MASK_DECLARATION_MISSING",
                rule_ref="MRC-BPE-CODE-MASK-001",
                message="The public scenario does not declare IMB.BPE_CODE as a masked design result.",
                action="Rebuild the scenario with an explicit IMB.BPE_CODE mask declaration.",
                field_ref="IMB.BPE_CODE",
            )
        )
    metrics = _demand_summary(imb, findings)
    if metrics["demand_total"] != 776:
        findings.append(
            _finding(
                "HCA03_DEMAND_TOTAL_MISMATCH",
                rule_ref="HCA03-INPUT-BASELINE",
                message="HCA03 aggregate demand is not 776.",
                action="Reconcile public demand.",
            )
        )
    if (metrics["frozen_count"], metrics["frozen_demand"]) != (66, 484):
        findings.append(
            _finding(
                "HCA03_FROZEN_BASELINE_MISMATCH",
                rule_ref="HCA03-INPUT-BASELINE",
                message="Frozen cohort is not 66 buildings and 484 demand.",
                action="Reconcile deployed buildings.",
            )
        )
    if (metrics["target_count"], metrics["target_demand"]) != (39, 292):
        findings.append(
            _finding(
                "HCA03_INCREMENTAL_BASELINE_MISMATCH",
                rule_ref="MRC-HCA03-INCREMENTAL-001",
                message="Target cohort is not 39 buildings and 292 demand.",
                action="Reconcile planned buildings without reading NR.",
            )
        )
    findings_tuple = tuple(findings)
    report = build_stage_review_report(
        stage=AssistedDesignStage.INPUT_AUDIT,
        findings=findings_tuple,
        metrics={"site_count": len(site), "imb_count": len(imb), **metrics},
        generated_at=generated_at,
    )
    run = StageRun.create(
        scenario_id=planner_input.scenario_id,
        stage=AssistedDesignStage.INPUT_AUDIT,
        input_digest=planner_input.public_digest,
        rule_digest=rule_digest,
        execution_context=planner_input.execution_mode,
        upstream_decision_digest=_EMPTY_DIGEST,
        candidate_ids=(),
        review_report_digest=report.report_digest,
        blocked_reason_codes=report.hard_failure_codes,
        generated_at=generated_at,
    )
    return Hca03InputAuditResult(run, report, findings_tuple)


def normalize_hca03_demands(
    planner_input: Hca03PlannerInput,
    audit_run: StageRun,
    *,
    rule_digest: str,
    generated_at: datetime,
) -> Hca03DemandResult:
    if audit_run.stage is not AssistedDesignStage.INPUT_AUDIT or audit_run.input_digest != planner_input.public_digest:
        raise StageContractError("STAGE_UPSTREAM_INVALID")
    if set(audit_run.blocked_reason_codes) - _HANDLED_AUDIT_CODES:
        finding = _finding(
            "UPSTREAM_BLOCKED",
            rule_ref="STAGE-UPSTREAM-GATE",
            message="Input audit is blocking; HCA03 demands were not generated.",
            action="Resolve input blockers and rerun.",
        )
        report = build_stage_review_report(
            stage=AssistedDesignStage.DEMAND_NORMALIZATION,
            findings=(finding,),
            metrics={"record_count": 0, "frozen_count": 0, "target_count": 0},
            generated_at=generated_at,
        )
        run = StageRun.create(
            scenario_id=planner_input.scenario_id,
            stage=AssistedDesignStage.DEMAND_NORMALIZATION,
            input_digest=planner_input.public_digest,
            rule_digest=rule_digest,
            execution_context=planner_input.execution_mode,
            upstream_decision_digest=audit_run.business_digest,
            candidate_ids=(),
            review_report_digest=report.report_digest,
            blocked_reason_codes=report.hard_failure_codes,
            generated_at=generated_at,
        )
        return Hca03DemandResult(run, report, (finding,), (), (), ())
    findings: list[StageFinding] = []
    demands: list[Hca03Demand] = []
    for index, row in sorted(
        planner_input.public_layers["IMB"].iterrows(),
        key=lambda item: str(item[1].get("CODE") or item[0]),
    ):
        premise_id = str(row.get("CODE") or f"ROW:{index}")
        status = _normalized(row.get("STATUT"))
        cohort = Hca03Cohort.TARGET if status == "EN PROJET" else Hca03Cohort.FROZEN
        residential = _optional_int(row.get("NB_LOC_RES"))
        commercial = _optional_int(row.get("NB_LOC_PRO"))
        total = _optional_int(row.get("NB_LOC_TOT"))
        unknown = tuple(
            field
            for field, value in (
                ("NB_LOC_RES", residential),
                ("NB_LOC_PRO", commercial),
                ("NB_LOC_TOT", total),
            )
            if value is None
        )
        if unknown:
            findings.append(
                _finding(
                    "DEMAND_UNKNOWN",
                    rule_ref="SHARED-CAPACITY-CONSERVATION-001",
                    message="Demand remains unknown.",
                    action="Confirm source demand; do not substitute zero.",
                    object_ref=f"IMB:{premise_id}",
                )
            )
        if None not in (residential, commercial, total) and residential + commercial != total:
            findings.append(
                _finding(
                    "DEMAND_NOT_CONSERVED",
                    rule_ref="SHARED-CAPACITY-CONSERVATION-001",
                    message="Building demand identity does not hold.",
                    action="Reconcile demand components.",
                    object_ref=f"IMB:{premise_id}",
                )
            )
        building_type = _optional_text(row.get("TYPE_BATIM"))
        if cohort is Hca03Cohort.TARGET and _normalized(building_type) != "IMMEUBLE COLLECTIF":
            findings.append(
                _finding(
                    "BUILDING_TYPE_UNSUPPORTED",
                    rule_ref="MRC-HCA03-DIRECT-ATTACH-001",
                    message="HCA03 target is not a confirmed collective building.",
                    action="Confirm the building access model.",
                    object_ref=f"IMB:{premise_id}",
                )
            )
        demand_id = stable_candidate_id(
            planner_input.scenario_id,
            AssistedDesignStage.DEMAND_NORMALIZATION,
            f"MRC-HCA03-INCREMENTAL-001@1.0.0:{cohort.value}",
            (f"IMB:{premise_id}",),
            1,
        )
        demands.append(
            Hca03Demand(
                demand_id=demand_id,
                premise_id=premise_id,
                cohort=cohort,
                residential_demand=residential,
                commercial_demand=commercial,
                total_demand=total,
                building_type=building_type,
                floor_count=_optional_int(row.get("NB_ETAGE")),
                vertical_riser_state=_optional_text(row.get("COL_MONTAN")),
                surveyed_access_mode=_optional_text(row.get("RACCORDEME")),
                source_status=status,
                unknown_fields=unknown,
            )
        )
    frozen = tuple(item for item in demands if item.cohort is Hca03Cohort.FROZEN)
    targets = tuple(item for item in demands if item.cohort is Hca03Cohort.TARGET)
    total_demand = sum(item.total_demand or 0 for item in demands)
    frozen_demand = sum(item.total_demand or 0 for item in frozen)
    target_demand = sum(item.total_demand or 0 for item in targets)
    for mismatch, condition in (
        ("HCA03_DEMAND_TOTAL_MISMATCH", total_demand != 776),
        ("HCA03_FROZEN_BASELINE_MISMATCH", (len(frozen), frozen_demand) != (66, 484)),
        ("HCA03_INCREMENTAL_BASELINE_MISMATCH", (len(targets), target_demand) != (39, 292)),
    ):
        if condition:
            findings.append(
                _finding(
                    mismatch,
                    rule_ref="HCA03-INPUT-BASELINE",
                    message="Normalized HCA03 demand differs from the research baseline.",
                    action="Reconcile public demand and status.",
                )
            )
    findings_tuple = tuple(findings)
    report = build_stage_review_report(
        stage=AssistedDesignStage.DEMAND_NORMALIZATION,
        findings=findings_tuple,
        metrics={
            "record_count": len(demands),
            "frozen_count": len(frozen),
            "target_count": len(targets),
            "total_demand": total_demand,
            "frozen_demand": frozen_demand,
            "target_demand": target_demand,
        },
        generated_at=generated_at,
    )
    run = StageRun.create(
        scenario_id=planner_input.scenario_id,
        stage=AssistedDesignStage.DEMAND_NORMALIZATION,
        input_digest=planner_input.public_digest,
        rule_digest=rule_digest,
        execution_context=planner_input.execution_mode,
        upstream_decision_digest=audit_run.business_digest,
        candidate_ids=tuple(item.demand_id for item in demands),
        review_report_digest=report.report_digest,
        blocked_reason_codes=report.hard_failure_codes,
        generated_at=generated_at,
    )
    return Hca03DemandResult(run, report, findings_tuple, tuple(demands), frozen, targets)


def run_hca03_assisted_design(
    scenario: ProjectedSurveyScenario,
    *,
    config_root: Path,
    mvp_config_path: Path,
    generated_at: datetime,
) -> Hca03AssistedDesignResult:
    """Run the public-input HCA03 planning track without reading full-design review data."""
    from .hca03_incremental import plan_hca03_incremental_options
    from .rule_authority import RuleExecutionContext
    from .rule_registry import load_engineering_rule_registry

    context = RuleExecutionContext(
        mode=RuleExecutionMode.SCENARIO,
        profile_id="MOROCCO_OBSERVED",
        project_id="HCA03",
        scenario_id="hca03_mvp_v1",
    )
    registry = load_engineering_rule_registry(
        Path(config_root) / "engineering_rules" / "base.yaml",
        Path(config_root) / "engineering_rules" / "research" / "morocco_observed.yaml",
        execution_context=context,
    )
    planner_input = Hca03PlannerInput.from_scenario(
        scenario,
        project_id="HCA03",
        execution_mode=RuleExecutionMode.SCENARIO,
        public_source_roles=("SURVEY_INPUT", "EXISTING_RESOURCE"),
    )
    audit = audit_hca03_input(
        planner_input,
        rule_digest=registry.digest,
        generated_at=generated_at,
    )
    demand = normalize_hca03_demands(
        planner_input,
        audit.stage_run,
        rule_digest=registry.digest,
        generated_at=generated_at,
    )
    options: tuple[object, ...] = ()
    if not demand.stage_run.blocked_reason_codes:
        options = plan_hca03_incremental_options(
            planner_input,
            demand,
            registry=registry,
            execution_context=context,
            config_path=Path(mvp_config_path),
            generated_at=generated_at,
        )
    summary = MappingProxyType(
        {
            "total_count": len(demand.all_demands),
            "total_demand": sum(int(item.total_demand or 0) for item in demand.all_demands),
            "frozen_count": len(demand.frozen_demands),
            "frozen_demand": sum(int(item.total_demand or 0) for item in demand.frozen_demands),
            "target_count": len(demand.target_demands),
            "target_demand": sum(int(item.total_demand or 0) for item in demand.target_demands),
            "option_count": len(options),
            "construction_grade": False,
        }
    )
    return Hca03AssistedDesignResult(planner_input, audit, demand, options, summary)


def run_hca03_dual_track_research(
    scenario: ProjectedSurveyScenario,
    review_layers: Mapping[str, gpd.GeoDataFrame],
    *,
    config_root: Path,
    mvp_config_path: Path,
    generated_at: datetime,
) -> Hca03DualTrackResult:
    """Run isolated public planning and existing-design review, then merge summaries only."""
    from .hca03_review import Hca03ReviewInput, review_hca03_existing_design

    assisted = run_hca03_assisted_design(
        scenario,
        config_root=config_root,
        mvp_config_path=mvp_config_path,
        generated_at=generated_at,
    )
    review_input = Hca03ReviewInput.from_layers(
        review_layers,
        project_id="HCA03",
        execution_mode=RuleExecutionMode.SCENARIO,
        source_role="EXISTING_DESIGN_REVIEW",
    )
    review = review_hca03_existing_design(review_input, generated_at=generated_at)
    summary = MappingProxyType(
        {
            **dict(assisted.summary),
            "repair_candidate_count": review.metrics["repair_candidate_count"],
            "unique_supported_count": review.metrics["unique_supported_count"],
            "multiple_candidate_count": review.metrics["multiple_candidate_count"],
            "unresolved_count": review.metrics["unresolved_count"],
            "coordinate_conflict_count": review.metrics["coordinate_conflict_count"],
            "source_mutation_count": review.metrics["source_mutation_count"],
            "auto_overwrite_source": review.metrics["auto_overwrite_source"],
            "planning_review_identity_overlap_count": 0,
            "construction_grade": False,
        }
    )
    return Hca03DualTrackResult(assisted, review, summary)


def run_hca03_detailed_assisted_design(
    scenario: ProjectedSurveyScenario,
    *,
    config_root: Path,
    mvp_config_path: Path,
    design_mode: object = "CONSERVATIVE",
    generated_at: datetime,
) -> Hca03DetailedDesignResult:
    """Run public-only detailed candidates while retaining every blocked corridor audit."""
    from .hca03_capacity import Hca03DesignMode, plan_hca03_capacity
    from .hca03_corridor import plan_hca03_corridor_alternatives
    from .hca03_design_review import review_hca03_detailed_option
    from .hca03_fibre_draft import draft_hca03_fibres
    from .hca03_scheme import select_hca03_schemes
    from .rule_authority import RuleExecutionContext
    from .rule_registry import load_engineering_rule_registry

    try:
        mode = Hca03DesignMode(design_mode)
    except (TypeError, ValueError) as exc:
        raise StageContractError("HCA03_DESIGN_MODE_INVALID") from exc
    base = run_hca03_assisted_design(
        scenario,
        config_root=config_root,
        mvp_config_path=mvp_config_path,
        generated_at=generated_at,
    )
    context = RuleExecutionContext(
        mode=RuleExecutionMode.SCENARIO,
        profile_id="MOROCCO_OBSERVED",
        project_id="HCA03",
        scenario_id="hca03_mvp_v1",
    )
    registry = load_engineering_rule_registry(
        Path(config_root) / "engineering_rules" / "base.yaml",
        Path(config_root) / "engineering_rules" / "research" / "morocco_observed.yaml",
        execution_context=context,
    )
    corridors: list[object] = []
    detailed: list[Hca03DetailedOptionResult] = []
    for access_option in base.options:
        corridor = plan_hca03_corridor_alternatives(
            base.planner_input,
            access_option,
            rule_digest=registry.digest,
            generated_at=generated_at,
        )
        corridors.append(corridor)
        if corridor.report.hard_failure_codes:
            continue
        for scheme in select_hca03_schemes(
            base.planner_input,
            access_option,
            corridor,
            rule_digest=registry.digest,
            generated_at=generated_at,
        ):
            if scheme.report.hard_failure_codes:
                continue
            capacity = plan_hca03_capacity(
                base.planner_input,
                scheme,
                mode=mode,
                registry=registry,
                execution_context=context,
                generated_at=generated_at,
            )
            if capacity.report.hard_failure_codes:
                continue
            fibre_draft = draft_hca03_fibres(
                base.planner_input,
                capacity,
                generated_at=generated_at,
            )
            if fibre_draft.report.hard_failure_codes:
                continue
            final_review = review_hca03_detailed_option(
                base.planner_input,
                access_option,
                corridor,
                scheme,
                capacity,
                fibre_draft,
                generated_at=generated_at,
            )
            option_key = f"{access_option.objective.value}:{scheme.routing_objective.value}"
            detailed.append(
                Hca03DetailedOptionResult(
                    option_key,
                    corridor,
                    scheme,
                    capacity,
                    fibre_draft,
                    final_review,
                )
            )
    summary = MappingProxyType(
        {
            **dict(base.summary),
            "design_mode": mode.value,
            "corridor_count": len(corridors),
            "blocked_corridor_count": sum(
                bool(item.report.hard_failure_codes) for item in corridors
            ),
            "detailed_option_count": len(detailed),
            "review_pass_count": sum(
                not item.final_review.report.hard_failure_codes for item in detailed
            ),
            "construction_grade": False,
        }
    )
    return Hca03DetailedDesignResult(base, tuple(corridors), tuple(detailed), summary)


__all__ = [
    "Hca03AssistedDesignResult",
    "Hca03Cohort",
    "Hca03Demand",
    "Hca03DemandResult",
    "Hca03DetailedDesignResult",
    "Hca03DetailedOptionResult",
    "Hca03DualTrackResult",
    "Hca03InputAuditResult",
    "Hca03PlannerInput",
    "audit_hca03_input",
    "normalize_hca03_demands",
    "run_hca03_assisted_design",
    "run_hca03_detailed_assisted_design",
    "run_hca03_dual_track_research",
]
