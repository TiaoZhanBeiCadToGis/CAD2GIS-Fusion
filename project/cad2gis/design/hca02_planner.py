"""HCA02 public-input audit and frozen-versus-incremental demand contract."""

from __future__ import annotations

import hashlib
import json
import math
from collections import Counter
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

from cad2gis.survey_scenarios import EvidenceRecord, ProjectedSurveyScenario
from cad2gis.survey_scenarios.projection import _canonical_frame
from scripts.freeze_design_input import BUSINESS_LAYERS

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
_PUBLIC_RESOURCE_LAYERS = ("BOITE", "PTECH", "CABLE", "INFRASTRUCTURE")
_FORBIDDEN_PUBLIC_DESIGN_LAYERS = ("ZPM", "ZNRO")
_NORMALIZATION_HANDLED_AUDIT_CODES = frozenset(
    {
        "DEMAND_FIELD_MISSING",
        "DEMAND_VALUE_INVALID",
        "DEMAND_NOT_CONSERVED",
        "HCA02_DEMAND_TOTAL_MISMATCH",
        "HCA02_FROZEN_BASELINE_MISMATCH",
        "HCA02_INCREMENTAL_BASELINE_MISMATCH",
    }
)
_ALIASES = {
    "TYPE_BATIMENT": ("TYPE_BATIMENT", "TYPE_BATIM"),
    "TYPE_CLIENT": ("TYPE_CLIENT", "TYPE_CLIEN"),
    "COL_MONTANTE": ("COL_MONTANTE", "COL_MONTAN"),
    "SOUS_SOL_COMMUN": ("SOUS_SOL_COMMUN", "SOUS_SOL_C"),
    "RACCORDEMENT": ("RACCORDEMENT", "RACCORDEME"),
}


class Hca02Cohort(str, Enum):
    FROZEN = "FROZEN"
    TARGET = "TARGET"


def _present(value: object) -> bool:
    if value is None:
        return False
    try:
        missing = pd.isna(value)
        if isinstance(missing, bool) and missing:
            return False
    except (TypeError, ValueError):
        pass
    return bool(str(value).strip()) if isinstance(value, str) else True


def _text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise StageContractError("STAGE_FIELD_INVALID", field=field)
    return value.strip()


def _normalized(value: object) -> str:
    return str(value).strip().upper() if _present(value) else ""


def _integral_nonnegative(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, Real):
        return False
    try:
        number = float(value)
    except (TypeError, ValueError):
        return False
    return math.isfinite(number) and number >= 0 and number.is_integer()


def _optional_int(value: object) -> int | None:
    return int(value) if _integral_nonnegative(value) else None


def _optional_text(value: object) -> str | None:
    return str(value).strip() if _present(value) else None


def _digest(payload: Mapping[str, Any]) -> str:
    encoded = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest().upper()


def _public_digest(layers: Mapping[str, gpd.GeoDataFrame], metadata: Mapping[str, Any]) -> str:
    return _digest(
        {
            **dict(metadata),
            "layers": {layer: _canonical_frame(layers[layer]) for layer in BUSINESS_LAYERS},
        }
    )


@dataclass(frozen=True)
class Hca02PlannerInput:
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
    ) -> Hca02PlannerInput:
        if not isinstance(scenario, ProjectedSurveyScenario):
            raise StageContractError("HCA02_INPUT_INVALID")
        if tuple(scenario.public_layers) != BUSINESS_LAYERS:
            raise StageContractError("HCA02_LAYER_SET_INVALID")
        try:
            mode = (
                execution_mode
                if isinstance(execution_mode, RuleExecutionMode)
                else RuleExecutionMode(execution_mode)
            )
        except (TypeError, ValueError) as exc:
            raise StageContractError("STAGE_ENUM_INVALID", field="execution_mode") from exc
        roles = tuple(sorted({_text(item, "public_source_roles").upper() for item in public_source_roles}))
        layers = MappingProxyType(
            {layer: scenario.public_layers[layer].copy(deep=True) for layer in BUSINESS_LAYERS}
        )
        metadata = {
            "scenario_id": scenario.scenario_id,
            "profile_id": scenario.profile_id,
            "project_id": _text(project_id, "project_id"),
            "execution_mode": mode.value,
            "masked_fields": sorted(scenario.masked_fields),
            "public_source_roles": list(roles),
        }
        return cls(
            scenario_id=_text(scenario.scenario_id, "scenario_id"),
            profile_id=_text(scenario.profile_id, "profile_id"),
            project_id=metadata["project_id"],
            execution_mode=mode,
            public_layers=layers,
            evidence=tuple(scenario.evidence),
            masked_fields=tuple(sorted(scenario.masked_fields)),
            public_source_roles=roles,
            public_digest=_public_digest(layers, metadata),
        )


@dataclass(frozen=True)
class Hca02Demand:
    demand_id: str
    premise_id: str
    cohort: Hca02Cohort
    residential_demand: int | None
    commercial_demand: int | None
    total_demand: int | None
    building_type: str | None
    client_type: str | None
    floor_count: int | None
    basement_state: str | None
    shared_basement_state: str | None
    vertical_riser_state: str | None
    surveyed_access_mode: str | None
    source_status: str
    field_evidence_refs: tuple[str, ...]
    unknown_fields: tuple[str, ...]


@dataclass(frozen=True)
class Hca02InputAuditResult:
    stage_run: StageRun
    report: StageReviewReport
    findings: tuple[StageFinding, ...]


@dataclass(frozen=True)
class Hca02DemandResult:
    stage_run: StageRun
    report: StageReviewReport
    findings: tuple[StageFinding, ...]
    all_demands: tuple[Hca02Demand, ...]
    frozen_demands: tuple[Hca02Demand, ...]
    target_demands: tuple[Hca02Demand, ...]


@dataclass(frozen=True)
class Hca02AssistedDesignResult:
    planner_input: Hca02PlannerInput
    audit: Hca02InputAuditResult
    demand: Hca02DemandResult
    common_stage_runs: tuple[StageRun, ...]
    options: tuple[object, ...]
    summary: Mapping[str, object]


def _finding(
    code: str,
    *,
    rule_ref: str,
    message: str,
    action: str,
    object_ref: str | None = None,
    field_ref: str | None = None,
    severity: StageFindingSeverity = StageFindingSeverity.ERROR,
    blocking: bool = True,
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


def _selection_codes(planner_input: Hca02PlannerInput, layer: str) -> set[str]:
    return {
        item.object_code
        for item in planner_input.evidence
        if item.layer == layer and item.field == "__SELECTION__" and item.visibility == "PUBLIC"
    }


def _audit_identity_and_geometry(
    frame: gpd.GeoDataFrame, findings: list[StageFinding]
) -> None:
    if "CODE" not in frame.columns:
        findings.append(
            _finding(
                "IMB_CODE_INVALID",
                rule_ref="HCA02-INPUT-IDENTITY",
                message="IMB CODE is missing.",
                action="Supply stable survey building identifiers.",
                field_ref="IMB.CODE",
            )
        )
    else:
        codes = [str(value).strip() for value in frame["CODE"] if _present(value)]
        if len(codes) != len(frame) or len(codes) != len(set(codes)):
            findings.append(
                _finding(
                    "IMB_CODE_INVALID",
                    rule_ref="HCA02-INPUT-IDENTITY",
                    message="IMB CODE contains missing or duplicate values.",
                    action="Resolve building identifiers before design.",
                    field_ref="IMB.CODE",
                )
            )
    missing = [
        str(row.get("CODE") or f"ROW:{index}")
        for index, row in frame.iterrows()
        if row.geometry is None or row.geometry.is_empty
    ]
    if missing:
        findings.append(
            _finding(
                "IMB_GEOMETRY_MISSING",
                rule_ref="HCA02-INPUT-GEOMETRY",
                message="One or more buildings lack usable geometry.",
                action="Confirm or capture building positions.",
                object_ref=f"IMB:{missing[0]}",
                field_ref="IMB.geometry",
            )
        )


def audit_hca02_input(
    planner_input: Hca02PlannerInput,
    *,
    rule_digest: str,
    generated_at: datetime,
) -> Hca02InputAuditResult:
    if not isinstance(planner_input, Hca02PlannerInput):
        raise StageContractError("HCA02_INPUT_INVALID")
    findings: list[StageFinding] = []
    if planner_input.project_id != "HCA02":
        findings.append(
            _finding(
                "PROJECT_SCOPE_INVALID",
                rule_ref="HCA02-PROJECT-SCOPE",
                message="Planner input is outside HCA02.",
                action="Select the HCA02 project scope.",
                field_ref="project_id",
            )
        )
    if planner_input.execution_mode not in {RuleExecutionMode.RESEARCH, RuleExecutionMode.SCENARIO}:
        findings.append(
            _finding(
                "EXECUTION_MODE_NOT_ALLOWED",
                rule_ref="HCA02-RESEARCH-MODE-GATE",
                message="HCA02 observed rules require research or scenario mode.",
                action="Use RESEARCH or an explicitly scoped SCENARIO context.",
                field_ref="execution_mode",
            )
        )
    if set(planner_input.public_source_roles) & _FORBIDDEN_SOURCE_ROLES:
        findings.append(
            _finding(
                "HIDDEN_TRUTH_LEAK_DETECTED",
                rule_ref="SAFETY-HIDDEN-TRUTH-001",
                message="Runtime input declares a hidden-truth source role.",
                action="Rebuild input from the isolated public projection.",
                field_ref="public_source_roles",
            )
        )
    for layer in _FORBIDDEN_PUBLIC_DESIGN_LAYERS:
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
    duplicate_resource_code_count = 0
    for layer in _PUBLIC_RESOURCE_LAYERS:
        frame = planner_input.public_layers[layer]
        if frame.empty:
            continue
        code_values = [str(value).strip() for value in frame.get("CODE", ()) if _present(value)]
        public_codes = set(code_values)
        for code, count in sorted(Counter(code_values).items()):
            if count <= 1:
                continue
            duplicate_resource_code_count += count - 1
            findings.append(
                _finding(
                    "RESOURCE_CODE_DUPLICATE",
                    rule_ref="HCA02-RESOURCE-IDENTITY",
                    message=f"{layer} contains {count} public records with the same code.",
                    action="Review the duplicate identities; do not rename source records automatically.",
                    object_ref=f"{layer}:{code}",
                    severity=StageFindingSeverity.WARNING,
                    blocking=False,
                )
            )
        if public_codes != _selection_codes(planner_input, layer):
            findings.append(
                _finding(
                    "HIDDEN_TRUTH_LEAK_DETECTED",
                    rule_ref="SAFETY-TEST-ASSUMPTION-001",
                    message=f"{layer} resources lack explicit scenario-selection evidence.",
                    action="Use the reviewed deployed-network closure projection.",
                    object_ref=layer,
                )
            )

    site = planner_input.public_layers["SITE"]
    imb = planner_input.public_layers["IMB"]
    if len(site) != 1:
        findings.append(
            _finding(
                "ROOT_SITE_NOT_UNIQUE",
                rule_ref="MRC-HCA02-INCREMENTAL-001",
                message="HCA02 requires exactly one public PM root.",
                action="Resolve the PM root before design.",
                object_ref="SITE",
            )
        )
    elif "TYPE" not in site.columns or _normalized(site.iloc[0].get("TYPE")) != "PM":
        findings.append(
            _finding(
                "ROOT_SITE_TYPE_INVALID",
                rule_ref="MRC-HCA02-INCREMENTAL-001",
                message="The single HCA02 SITE is not identified as PM.",
                action="Confirm and classify the root SITE.",
                object_ref="SITE",
                field_ref="SITE.TYPE",
            )
        )
    if len(imb) != 100:
        findings.append(
            _finding(
                "IMB_COUNT_MISMATCH",
                rule_ref="HCA02-INPUT-BASELINE",
                message="HCA02 public input must contain 100 surveyed buildings.",
                action="Reconcile the survey inventory.",
                object_ref="IMB",
            )
        )
    _audit_identity_and_geometry(imb, findings)
    if site.crs is None or imb.crs is None:
        findings.append(
            _finding(
                "CRS_UNKNOWN",
                rule_ref="SAFETY-CRS-CONFIRMATION-001",
                message="SITE or IMB CRS is unknown.",
                action="Confirm the source CRS.",
                field_ref="INPUT.CRS",
            )
        )
    elif str(site.crs).upper() != str(imb.crs).upper():
        findings.append(
            _finding(
                "CRS_MISMATCH",
                rule_ref="SAFETY-CRS-CONFIRMATION-001",
                message="SITE and IMB do not share one CRS.",
                action="Reproject from confirmed source CRS.",
                field_ref="INPUT.CRS",
            )
        )
    if "BPE_CODE" in imb.columns and any(_present(value) for value in imb["BPE_CODE"]):
        findings.append(
            _finding(
                "ANSWER_FIELD_NOT_MASKED",
                rule_ref="MRC-BPE-CODE-MASK-001",
                message="IMB.BPE_CODE contains designed assignment values.",
                action="Mask BPE_CODE before cohort selection or candidate generation.",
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

    required = ("NB_LOC_RES", "NB_LOC_PRO", "NB_LOC_TOT")
    demand_valid = set(required).issubset(imb.columns)
    demand_total = frozen_demand = target_demand = 0
    frozen_count = target_count = 0
    if not demand_valid:
        findings.append(
            _finding(
                "DEMAND_FIELD_MISSING",
                rule_ref="SHARED-CAPACITY-CONSERVATION-001",
                message="Required building demand fields are missing.",
                action="Complete residential, commercial, and total demand fields.",
                field_ref="IMB.DEMAND",
            )
        )
    if "STATUT" not in imb.columns:
        findings.append(
            _finding(
                "COHORT_STATUS_INVALID",
                rule_ref="MRC-HCA02-INCREMENTAL-001",
                message="IMB status is required for the HCA02 scenario cohort.",
                action="Confirm the scenario task cohort without inferring NR semantics.",
                field_ref="IMB.STATUT",
            )
        )
        demand_valid = False
    else:
        invalid_statuses = sorted(
            {_normalized(value) for value in imb["STATUT"]} - {"DEPLOYE", "EN PROJET"}
        )
        if invalid_statuses:
            findings.append(
                _finding(
                    "COHORT_STATUS_INVALID",
                    rule_ref="MRC-HCA02-INCREMENTAL-001",
                    message="IMB status cannot be mapped to the frozen or incremental scenario cohort.",
                    action="Confirm the status or explicitly define a scenario cohort.",
                    field_ref="IMB.STATUT",
                )
            )
    if set(required).issubset(imb.columns):
        for index, row in imb.iterrows():
            status = _normalized(row.get("STATUT"))
            if status == "DEPLOYE":
                frozen_count += 1
            elif status == "EN PROJET":
                target_count += 1
            values = [row[field] for field in required]
            if not all(_integral_nonnegative(value) for value in values):
                demand_valid = False
                findings.append(
                    _finding(
                        "DEMAND_VALUE_INVALID",
                        rule_ref="SHARED-CAPACITY-CONSERVATION-001",
                        message="Demand contains an unknown, negative, or non-integer value.",
                        action="Confirm demand without substituting zero.",
                        object_ref=f"IMB:{row.get('CODE') or index}",
                        field_ref="IMB.DEMAND",
                    )
                )
                continue
            residential, commercial, total = (int(value) for value in values)
            demand_total += total
            if status == "DEPLOYE":
                frozen_demand += total
            elif status == "EN PROJET":
                target_demand += total
            if residential + commercial != total:
                demand_valid = False
                findings.append(
                    _finding(
                        "DEMAND_NOT_CONSERVED",
                        rule_ref="SHARED-CAPACITY-CONSERVATION-001",
                        message="Residential plus commercial demand differs from total demand.",
                        action="Reconcile the three demand values.",
                        object_ref=f"IMB:{row.get('CODE') or index}",
                        field_ref="IMB.DEMAND",
                    )
                )
    if demand_valid and demand_total != 498:
        findings.append(
            _finding(
                "HCA02_DEMAND_TOTAL_MISMATCH",
                rule_ref="HCA02-INPUT-BASELINE",
                message="HCA02 aggregate public demand is not 498.",
                action="Reconcile the public survey demand inventory.",
                field_ref="IMB.NB_LOC_TOT",
            )
        )
    if demand_valid and (frozen_count != 55 or frozen_demand != 250):
        findings.append(
            _finding(
                "HCA02_FROZEN_BASELINE_MISMATCH",
                rule_ref="HCA02-INPUT-BASELINE",
                message="HCA02 frozen cohort is not 55 buildings and 250 demand.",
                action="Reconcile the deployed cohort before incremental design.",
                field_ref="IMB.STATUT",
            )
        )
    if demand_valid and (target_count != 45 or target_demand != 248):
        findings.append(
            _finding(
                "HCA02_INCREMENTAL_BASELINE_MISMATCH",
                rule_ref="MRC-HCA02-INCREMENTAL-001",
                message="HCA02 incremental cohort is not 45 buildings and 248 demand.",
                action="Reconcile the scenario cohort before candidate generation.",
                field_ref="IMB.STATUT",
            )
        )

    findings_tuple = tuple(findings)
    report = build_stage_review_report(
        stage=AssistedDesignStage.INPUT_AUDIT,
        findings=findings_tuple,
        metrics={
            "site_count": len(site),
            "imb_count": len(imb),
            "demand_total": demand_total,
            "frozen_count": frozen_count,
            "frozen_demand": frozen_demand,
            "target_count": target_count,
            "target_demand": target_demand,
            "duplicate_resource_code_count": duplicate_resource_code_count,
        },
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
    return Hca02InputAuditResult(run, report, findings_tuple)


def _alias(row: pd.Series, canonical: str) -> tuple[str, object]:
    for field in _ALIASES.get(canonical, (canonical,)):
        if field in row.index:
            return field, row[field]
    return canonical, None


def _evidence_refs(
    planner_input: Hca02PlannerInput, object_code: str, fields: set[str]
) -> tuple[str, ...]:
    return tuple(
        sorted(
            {
                f"{item.layer}:{item.object_code}:{item.field}:{item.rule_id}"
                for item in planner_input.evidence
                if item.layer == "IMB" and item.object_code == object_code and item.field in fields
            }
        )
    )


def _blocked_normalization(
    planner_input: Hca02PlannerInput,
    audit_run: StageRun,
    *,
    rule_digest: str,
    generated_at: datetime,
) -> Hca02DemandResult:
    finding = _finding(
        "UPSTREAM_BLOCKED",
        rule_ref="STAGE-UPSTREAM-GATE",
        message="Input audit is blocking; HCA02 demand records were not generated.",
        action="Resolve non-demand input blockers and rerun the audit.",
    )
    report = build_stage_review_report(
        stage=AssistedDesignStage.DEMAND_NORMALIZATION,
        findings=(finding,),
        metrics={
            "record_count": 0,
            "frozen_count": 0,
            "target_count": 0,
            "total_demand": 0,
            "frozen_demand": 0,
            "target_demand": 0,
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
        candidate_ids=(),
        review_report_digest=report.report_digest,
        blocked_reason_codes=report.hard_failure_codes,
        generated_at=generated_at,
    )
    return Hca02DemandResult(run, report, (finding,), (), (), ())


def normalize_hca02_incremental_demands(
    planner_input: Hca02PlannerInput,
    audit_run: StageRun,
    *,
    rule_digest: str,
    generated_at: datetime,
) -> Hca02DemandResult:
    if audit_run.stage is not AssistedDesignStage.INPUT_AUDIT:
        raise StageContractError("STAGE_UPSTREAM_INVALID")
    if audit_run.input_digest != planner_input.public_digest:
        raise StageContractError("STAGE_UPSTREAM_INVALID", reason="input_digest")
    if set(audit_run.blocked_reason_codes) - _NORMALIZATION_HANDLED_AUDIT_CODES:
        return _blocked_normalization(
            planner_input,
            audit_run,
            rule_digest=rule_digest,
            generated_at=generated_at,
        )

    findings: list[StageFinding] = []
    demands: list[Hca02Demand] = []
    for index, row in sorted(
        planner_input.public_layers["IMB"].iterrows(),
        key=lambda item: str(item[1].get("CODE") or item[0]),
    ):
        premise_id = str(row.get("CODE") or f"ROW:{index}")
        status = _normalized(row.get("STATUT"))
        cohort = Hca02Cohort.TARGET if status == "EN PROJET" else Hca02Cohort.FROZEN
        values: dict[str, int | None] = {}
        actual_fields = {"CODE", "STATUT"}
        unknown_fields: set[str] = set()
        for field in ("NB_LOC_RES", "NB_LOC_PRO", "NB_LOC_TOT"):
            value = row[field] if field in row.index else None
            actual_fields.add(field)
            values[field] = _optional_int(value)
            if values[field] is None:
                unknown_fields.add(field)
                findings.append(
                    _finding(
                        "DEMAND_UNKNOWN" if not _present(value) else "DEMAND_VALUE_INVALID",
                        rule_ref="SHARED-CAPACITY-CONSERVATION-001",
                        message=f"{field} is unknown or invalid and remains unresolved.",
                        action="Confirm the source demand; do not substitute zero.",
                        object_ref=f"IMB:{premise_id}",
                        field_ref=f"IMB.{field}",
                    )
                )
        if None not in values.values() and values["NB_LOC_RES"] + values["NB_LOC_PRO"] != values["NB_LOC_TOT"]:
            findings.append(
                _finding(
                    "DEMAND_NOT_CONSERVED",
                    rule_ref="SHARED-CAPACITY-CONSERVATION-001",
                    message="Building demand identity does not hold.",
                    action="Reconcile residential, commercial, and total demand.",
                    object_ref=f"IMB:{premise_id}",
                    field_ref="IMB.DEMAND",
                )
            )
        attributes: dict[str, object] = {}
        for canonical in (
            "TYPE_BATIMENT",
            "TYPE_CLIENT",
            "NB_ETAGE",
            "SOUS_SOL",
            "SOUS_SOL_COMMUN",
            "COL_MONTANTE",
            "RACCORDEMENT",
        ):
            actual, value = _alias(row, canonical)
            actual_fields.add(actual)
            attributes[canonical] = value
            if not _present(value):
                unknown_fields.add(canonical)
        building_type = _optional_text(attributes["TYPE_BATIMENT"])
        if cohort is Hca02Cohort.TARGET and _normalized(building_type) not in {
            "IMMEUBLE COLLECTIF",
            "VILLA",
        }:
            findings.append(
                _finding(
                    "BUILDING_TYPE_UNSUPPORTED",
                    rule_ref="MRC-HCA02-MIXED-ACCESS-001",
                    message="Incremental building type cannot be mapped to a supported access strategy.",
                    action="Confirm whether the target is a collective building or villa before planning.",
                    object_ref=f"IMB:{premise_id}",
                    field_ref="IMB.TYPE_BATIMENT",
                )
            )
        demand_id = stable_candidate_id(
            planner_input.scenario_id,
            AssistedDesignStage.DEMAND_NORMALIZATION,
            f"MRC-HCA02-INCREMENTAL-001@1.0.0:{cohort.value}",
            (f"IMB:{premise_id}",),
            1,
        )
        demands.append(
            Hca02Demand(
                demand_id=demand_id,
                premise_id=premise_id,
                cohort=cohort,
                residential_demand=values["NB_LOC_RES"],
                commercial_demand=values["NB_LOC_PRO"],
                total_demand=values["NB_LOC_TOT"],
                building_type=building_type,
                client_type=_optional_text(attributes["TYPE_CLIENT"]),
                floor_count=_optional_int(attributes["NB_ETAGE"]),
                basement_state=_optional_text(attributes["SOUS_SOL"]),
                shared_basement_state=_optional_text(attributes["SOUS_SOL_COMMUN"]),
                vertical_riser_state=_optional_text(attributes["COL_MONTANTE"]),
                surveyed_access_mode=_optional_text(attributes["RACCORDEMENT"]),
                source_status=status,
                field_evidence_refs=_evidence_refs(planner_input, premise_id, actual_fields),
                unknown_fields=tuple(sorted(unknown_fields)),
            )
        )

    frozen = tuple(item for item in demands if item.cohort is Hca02Cohort.FROZEN)
    targets = tuple(item for item in demands if item.cohort is Hca02Cohort.TARGET)
    total_demand = sum(item.total_demand or 0 for item in demands)
    frozen_demand = sum(item.total_demand or 0 for item in frozen)
    target_demand = sum(item.total_demand or 0 for item in targets)
    if all(item.total_demand is not None for item in demands):
        if total_demand != 498:
            findings.append(
                _finding(
                    "HCA02_DEMAND_TOTAL_MISMATCH",
                    rule_ref="HCA02-INPUT-BASELINE",
                    message="Normalized HCA02 demand does not match the 498-demand research baseline.",
                    action="Reconcile the public survey demand inventory.",
                    field_ref="IMB.NB_LOC_TOT",
                )
            )
        if len(frozen) != 55 or frozen_demand != 250:
            findings.append(
                _finding(
                    "HCA02_FROZEN_BASELINE_MISMATCH",
                    rule_ref="HCA02-INPUT-BASELINE",
                    message="Normalized frozen cohort differs from 55 buildings and 250 demand.",
                    action="Reconcile the deployed scenario cohort.",
                    field_ref="IMB.STATUT",
                )
            )
        if len(targets) != 45 or target_demand != 248:
            findings.append(
                _finding(
                    "HCA02_INCREMENTAL_BASELINE_MISMATCH",
                    rule_ref="MRC-HCA02-INCREMENTAL-001",
                    message="Normalized target cohort differs from 45 buildings and 248 demand.",
                    action="Reconcile the incremental scenario cohort.",
                    field_ref="IMB.STATUT",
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
    return Hca02DemandResult(run, report, findings_tuple, tuple(demands), frozen, targets)


def run_hca02_assisted_design(
    scenario: ProjectedSurveyScenario,
    *,
    config_root: Path,
    mvp_config_path: Path,
    generated_at: datetime,
) -> Hca02AssistedDesignResult:
    """Run the research-only HCA02 incremental chain without publishing GIS outputs."""
    from .hca02_incremental import plan_hca02_incremental_options
    from .rule_authority import RuleExecutionContext
    from .rule_registry import load_engineering_rule_registry

    context = RuleExecutionContext(
        mode=RuleExecutionMode.SCENARIO,
        profile_id="MOROCCO_OBSERVED",
        project_id="HCA02",
        scenario_id="hca02_mvp_v1",
    )
    registry = load_engineering_rule_registry(
        Path(config_root) / "engineering_rules" / "base.yaml",
        Path(config_root) / "engineering_rules" / "research" / "morocco_observed.yaml",
        execution_context=context,
    )
    planner_input = Hca02PlannerInput.from_scenario(
        scenario,
        project_id="HCA02",
        execution_mode=RuleExecutionMode.SCENARIO,
        public_source_roles=("SURVEY_INPUT", "EXISTING_RESOURCE"),
    )
    audit = audit_hca02_input(
        planner_input,
        rule_digest=registry.digest,
        generated_at=generated_at,
    )
    demand = normalize_hca02_incremental_demands(
        planner_input,
        audit.stage_run,
        rule_digest=registry.digest,
        generated_at=generated_at,
    )
    common = (audit.stage_run, demand.stage_run)
    options: tuple[object, ...] = ()
    if not demand.stage_run.blocked_reason_codes:
        options = plan_hca02_incremental_options(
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
    return Hca02AssistedDesignResult(
        planner_input=planner_input,
        audit=audit,
        demand=demand,
        common_stage_runs=common,
        options=options,
        summary=summary,
    )


__all__ = [
    "Hca02AssistedDesignResult",
    "Hca02Cohort",
    "Hca02Demand",
    "Hca02DemandResult",
    "Hca02InputAuditResult",
    "Hca02PlannerInput",
    "audit_hca02_input",
    "normalize_hca02_incremental_demands",
    "run_hca02_assisted_design",
]
