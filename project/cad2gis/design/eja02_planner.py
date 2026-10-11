"""EJA02 public-input audit and source-preserving demand normalization."""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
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
_FORBIDDEN_PUBLIC_DESIGN_LAYERS = ("BOITE", "CABLE", "ZPM", "ZNRO")
_NORMALIZATION_HANDLED_AUDIT_CODES = frozenset(
    {
        "DEMAND_FIELD_MISSING",
        "DEMAND_VALUE_INVALID",
        "DEMAND_NOT_CONSERVED",
        "EJA02_DEMAND_TOTAL_MISMATCH",
    }
)
_ALIASES = {
    "TYPE_BATIMENT": ("TYPE_BATIMENT", "TYPE_BATIM"),
    "TYPE_CLIENT": ("TYPE_CLIENT", "TYPE_CLIEN"),
    "COL_MONTANTE": ("COL_MONTANTE", "COL_MONTAN"),
    "SOUS_SOL_COMMUN": ("SOUS_SOL_COMMUN", "SOUS_SOL_C"),
    "RACCORDEMENT": ("RACCORDEMENT", "RACCORDEME"),
}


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
class Eja02PlannerInput:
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
    ) -> Eja02PlannerInput:
        if not isinstance(scenario, ProjectedSurveyScenario):
            raise StageContractError("EJA02_INPUT_INVALID")
        if tuple(scenario.public_layers) != BUSINESS_LAYERS:
            raise StageContractError("EJA02_LAYER_SET_INVALID")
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
class NormalizedDemand:
    demand_id: str
    premise_id: str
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
    field_evidence_refs: tuple[str, ...]
    unknown_fields: tuple[str, ...]


@dataclass(frozen=True)
class InputAuditResult:
    stage_run: StageRun
    report: StageReviewReport
    findings: tuple[StageFinding, ...]


@dataclass(frozen=True)
class DemandNormalizationResult:
    stage_run: StageRun
    report: StageReviewReport
    findings: tuple[StageFinding, ...]
    demands: tuple[NormalizedDemand, ...]


@dataclass(frozen=True)
class Eja02DesignOption:
    objective: str
    stage_runs: tuple[StageRun, ...]
    aggregation: object
    logical_tree: object
    access: object
    routing: object
    capacity: object | None
    final_review: object | None


@dataclass(frozen=True)
class Eja02AssistedDesignResult:
    planner_input: Eja02PlannerInput
    common_stage_runs: tuple[StageRun, ...]
    options: tuple[Eja02DesignOption, ...]
    scores: tuple[object, ...] = ()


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


def _integral_nonnegative(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, Real):
        return False
    numeric = float(value)
    return math.isfinite(numeric) and numeric >= 0 and numeric.is_integer()


def _selection_codes(planner_input: Eja02PlannerInput, layer: str) -> set[str]:
    return {
        item.object_code
        for item in planner_input.evidence
        if item.layer == layer
        and item.field == "__SELECTION__"
        and item.rule_id == "TEST_ASSUMPTION:SOURCE_RESOURCE_SUBSET"
        and item.visibility == "PUBLIC"
    }


def audit_eja02_input(
    planner_input: Eja02PlannerInput,
    *,
    rule_digest: str,
    generated_at: datetime,
) -> InputAuditResult:
    if not isinstance(planner_input, Eja02PlannerInput):
        raise StageContractError("EJA02_INPUT_INVALID")
    findings: list[StageFinding] = []
    if planner_input.project_id != "EJA02-MRJ02":
        findings.append(
            _finding(
                "PROJECT_SCOPE_INVALID",
                rule_ref="EJA02-PROJECT-SCOPE",
                message="Planner input is outside EJA02-MRJ02.",
                action="Select the EJA02-MRJ02 project scope.",
                field_ref="project_id",
            )
        )
    if planner_input.execution_mode not in {RuleExecutionMode.RESEARCH, RuleExecutionMode.SCENARIO}:
        findings.append(
            _finding(
                "EXECUTION_MODE_NOT_ALLOWED",
                rule_ref="EJA02-RESEARCH-MODE-GATE",
                message="EJA02 MVP rules require explicit research or scenario mode.",
                action="Use RESEARCH or an explicitly scoped SCENARIO context.",
                field_ref="execution_mode",
            )
        )
    forbidden_roles = sorted(set(planner_input.public_source_roles) & _FORBIDDEN_SOURCE_ROLES)
    if forbidden_roles:
        findings.append(
            _finding(
                "HIDDEN_TRUTH_LEAK_DETECTED",
                rule_ref="SAFETY-HIDDEN-TRUTH-001",
                message="Runtime input declares a hidden-truth source role.",
                action="Rebuild the planner input from the isolated public projection.",
                field_ref="public_source_roles",
            )
        )
    for layer in _FORBIDDEN_PUBLIC_DESIGN_LAYERS:
        if not planner_input.public_layers[layer].empty:
            findings.append(
                _finding(
                    "HIDDEN_TRUTH_LEAK_DETECTED",
                    rule_ref="SAFETY-HIDDEN-TRUTH-001",
                    message=f"Designed layer {layer} is non-empty in runtime input.",
                    action="Remove designed objects and keep them in the isolated evaluation side.",
                    object_ref=layer,
                )
            )
    for layer in ("PTECH", "INFRASTRUCTURE"):
        frame = planner_input.public_layers[layer]
        if frame.empty:
            continue
        selected = _selection_codes(planner_input, layer)
        public_codes = {
            str(value).strip() for value in frame.get("CODE", []) if _present(value)
        }
        if public_codes != selected:
            findings.append(
                _finding(
                    "HIDDEN_TRUTH_LEAK_DETECTED",
                    rule_ref="SAFETY-TEST-ASSUMPTION-001",
                    message=f"{layer} resources lack explicit scenario-selection evidence.",
                    action="Use the reviewed SOURCE_RESOURCE_SUBSET projection or remove the resources.",
                    object_ref=layer,
                )
            )

    site = planner_input.public_layers["SITE"]
    imb = planner_input.public_layers["IMB"]
    if len(site) != 1:
        findings.append(
            _finding(
                "ROOT_SITE_NOT_UNIQUE",
                rule_ref="MRC-EJA02-TREE-001",
                message="EJA02 requires exactly one public PM root.",
                action="Resolve the PM root before design.",
                object_ref="SITE",
            )
        )
    elif "TYPE" not in site.columns or str(site.iloc[0].get("TYPE") or "").strip().upper() != "PM":
        findings.append(
            _finding(
                "ROOT_SITE_TYPE_INVALID",
                rule_ref="MRC-EJA02-TREE-001",
                message="The single EJA02 SITE is not identified as PM.",
                action="Confirm and classify the root SITE.",
                object_ref="SITE",
                field_ref="SITE.TYPE",
            )
        )
    if len(imb) != 47:
        findings.append(
            _finding(
                "IMB_COUNT_MISMATCH",
                rule_ref="EJA02-INPUT-BASELINE",
                message="EJA02 public input must contain 47 surveyed buildings.",
                action="Reconcile the survey inventory.",
                object_ref="IMB",
            )
        )
    if "CODE" not in imb.columns:
        findings.append(
            _finding(
                "IMB_CODE_INVALID", rule_ref="EJA02-INPUT-IDENTITY",
                message="IMB CODE is missing.", action="Supply stable survey building identifiers.",
                field_ref="IMB.CODE",
            )
        )
    else:
        codes = [str(value).strip() for value in imb["CODE"] if _present(value)]
        if len(codes) != len(imb) or len(codes) != len(set(codes)):
            findings.append(
                _finding(
                    "IMB_CODE_INVALID", rule_ref="EJA02-INPUT-IDENTITY",
                    message="IMB CODE contains missing or duplicate values.",
                    action="Resolve building identifiers before design.", field_ref="IMB.CODE",
                )
            )
    missing_geometry = [
        str(row.get("CODE") or f"ROW:{index}")
        for index, row in imb.iterrows()
        if row.geometry is None or row.geometry.is_empty
    ]
    if missing_geometry:
        findings.append(
            _finding(
                "IMB_GEOMETRY_MISSING", rule_ref="EJA02-INPUT-GEOMETRY",
                message="One or more buildings lack usable geometry.",
                action="Confirm or capture building positions.",
                object_ref=f"IMB:{missing_geometry[0]}", field_ref="IMB.geometry",
            )
        )
    crs_values = {str(frame.crs).upper() for frame in (site, imb) if frame.crs is not None}
    if site.crs is None or imb.crs is None:
        findings.append(
            _finding(
                "CRS_UNKNOWN", rule_ref="SAFETY-CRS-CONFIRMATION-001",
                message="SITE or IMB CRS is unknown.",
                action="Confirm the CRS or explicitly classify the input as relative-space research.",
                field_ref="INPUT.CRS",
            )
        )
    elif len(crs_values) != 1:
        findings.append(
            _finding(
                "CRS_MISMATCH", rule_ref="SAFETY-CRS-CONFIRMATION-001",
                message="SITE and IMB do not share one CRS.", action="Reproject from confirmed source CRS.",
                field_ref="INPUT.CRS",
            )
        )
    if "BPE_CODE" in imb.columns and any(_present(value) for value in imb["BPE_CODE"]):
        findings.append(
            _finding(
                "ANSWER_FIELD_NOT_MASKED", rule_ref="MRC-BPE-CODE-MASK-001",
                message="IMB.BPE_CODE contains designed assignment values.",
                action="Mask BPE_CODE before candidate generation.", field_ref="IMB.BPE_CODE",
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
    demand_total = 0
    demand_valid = True
    required = ("NB_LOC_RES", "NB_LOC_PRO", "NB_LOC_TOT")
    if not set(required).issubset(imb.columns):
        demand_valid = False
        findings.append(
            _finding(
                "DEMAND_FIELD_MISSING", rule_ref="MRC-EJA02-PBO-PER-BUILDING-001",
                message="Required building demand fields are missing.",
                action="Complete residential, commercial, and total demand fields.", field_ref="IMB.DEMAND",
            )
        )
    else:
        for index, row in imb.iterrows():
            values = [row[field] for field in required]
            if not all(_integral_nonnegative(value) for value in values):
                demand_valid = False
                findings.append(
                    _finding(
                        "DEMAND_VALUE_INVALID", rule_ref="SHARED-CAPACITY-CONSERVATION-001",
                        message="Demand contains an unknown, negative, or non-integer value.",
                        action="Confirm the building demand without substituting zero.",
                        object_ref=f"IMB:{row.get('CODE') or index}", field_ref="IMB.DEMAND",
                    )
                )
                break
            residential, commercial, total = (int(value) for value in values)
            demand_total += total
            if residential + commercial != total:
                demand_valid = False
                findings.append(
                    _finding(
                        "DEMAND_NOT_CONSERVED", rule_ref="SHARED-CAPACITY-CONSERVATION-001",
                        message="Residential plus commercial demand differs from total demand.",
                        action="Reconcile the three demand values.",
                        object_ref=f"IMB:{row.get('CODE') or index}", field_ref="IMB.DEMAND",
                    )
                )
                break
    if demand_valid and demand_total != 804:
        findings.append(
            _finding(
                "EJA02_DEMAND_TOTAL_MISMATCH", rule_ref="EJA02-INPUT-BASELINE",
                message="EJA02 aggregate public demand is not 804.",
                action="Reconcile the public survey demand inventory.", field_ref="IMB.NB_LOC_TOT",
            )
        )

    findings_tuple = tuple(findings)
    report = build_stage_review_report(
        stage=AssistedDesignStage.INPUT_AUDIT,
        findings=findings_tuple,
        metrics={"site_count": len(site), "imb_count": len(imb), "demand_total": demand_total},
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
    return InputAuditResult(run, report, findings_tuple)


def _alias(row: pd.Series, canonical: str) -> tuple[str, object]:
    for field in _ALIASES.get(canonical, (canonical,)):
        if field in row.index:
            return field, row[field]
    return canonical, None


def _optional_text(value: object) -> str | None:
    return str(value).strip() if _present(value) else None


def _optional_int(value: object) -> int | None:
    return int(value) if _integral_nonnegative(value) else None


def _evidence_refs(
    planner_input: Eja02PlannerInput, object_code: str, fields: set[str]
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


def normalize_eja02_demands(
    planner_input: Eja02PlannerInput,
    audit_run: StageRun,
    *,
    rule_digest: str,
    generated_at: datetime,
) -> DemandNormalizationResult:
    if audit_run.stage is not AssistedDesignStage.INPUT_AUDIT:
        raise StageContractError("STAGE_UPSTREAM_INVALID")
    if audit_run.input_digest != planner_input.public_digest:
        raise StageContractError("STAGE_UPSTREAM_INVALID", reason="input_digest")
    upstream_blockers = set(audit_run.blocked_reason_codes) - _NORMALIZATION_HANDLED_AUDIT_CODES
    if upstream_blockers:
        finding = _finding(
            "UPSTREAM_BLOCKED",
            rule_ref="STAGE-UPSTREAM-GATE",
            message="Input audit is blocking; demand records were not generated.",
            action="Resolve all input-audit blockers and run the audit again.",
        )
        report = build_stage_review_report(
            stage=AssistedDesignStage.DEMAND_NORMALIZATION,
            findings=(finding,),
            metrics={
                "record_count": 0,
                "known_total_count": 0,
                "residential_total": 0,
                "commercial_total": 0,
                "total_demand": 0,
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
        return DemandNormalizationResult(run, report, (finding,), ())
    imb = planner_input.public_layers["IMB"]
    findings: list[StageFinding] = []
    demands: list[NormalizedDemand] = []
    for index, row in sorted(
        imb.iterrows(), key=lambda item: str(item[1].get("CODE") or item[0])
    ):
        premise_id = str(row.get("CODE") or f"ROW:{index}")
        demand_values: dict[str, int | None] = {}
        actual_fields: set[str] = {"CODE"}
        unknown_fields: set[str] = set()
        for field in ("NB_LOC_RES", "NB_LOC_PRO", "NB_LOC_TOT"):
            value = row[field] if field in row.index else None
            actual_fields.add(field)
            parsed = _optional_int(value)
            demand_values[field] = parsed
            if parsed is None:
                unknown_fields.add(field)
                findings.append(
                    _finding(
                        "DEMAND_UNKNOWN" if not _present(value) else "DEMAND_VALUE_INVALID",
                        rule_ref="SHARED-CAPACITY-CONSERVATION-001",
                        message=f"{field} is unknown or invalid and remains unresolved.",
                        action="Confirm the source demand; do not substitute zero.",
                        object_ref=f"IMB:{premise_id}", field_ref=f"IMB.{field}",
                    )
                )
        residential = demand_values["NB_LOC_RES"]
        commercial = demand_values["NB_LOC_PRO"]
        total = demand_values["NB_LOC_TOT"]
        if None not in (residential, commercial, total) and residential + commercial != total:
            findings.append(
                _finding(
                    "DEMAND_NOT_CONSERVED", rule_ref="SHARED-CAPACITY-CONSERVATION-001",
                    message="Building demand identity does not hold.",
                    action="Reconcile residential, commercial, and total demand.",
                    object_ref=f"IMB:{premise_id}", field_ref="IMB.DEMAND",
                )
            )
        attribute_values: dict[str, object] = {}
        for canonical in (
            "TYPE_BATIMENT", "TYPE_CLIENT", "NB_ETAGE", "SOUS_SOL", "SOUS_SOL_COMMUN",
            "COL_MONTANTE", "RACCORDEMENT",
        ):
            actual, value = _alias(row, canonical)
            actual_fields.add(actual)
            attribute_values[canonical] = value
            if not _present(value):
                unknown_fields.add(canonical)
        demand_id = stable_candidate_id(
            planner_input.scenario_id,
            AssistedDesignStage.DEMAND_NORMALIZATION,
            "MRC-EJA02-PBO-PER-BUILDING-001@1.0.0",
            (f"IMB:{premise_id}",),
            1,
        )
        demands.append(
            NormalizedDemand(
                demand_id=demand_id,
                premise_id=premise_id,
                residential_demand=residential,
                commercial_demand=commercial,
                total_demand=total,
                building_type=_optional_text(attribute_values["TYPE_BATIMENT"]),
                client_type=_optional_text(attribute_values["TYPE_CLIENT"]),
                floor_count=_optional_int(attribute_values["NB_ETAGE"]),
                basement_state=_optional_text(attribute_values["SOUS_SOL"]),
                shared_basement_state=_optional_text(attribute_values["SOUS_SOL_COMMUN"]),
                vertical_riser_state=_optional_text(attribute_values["COL_MONTANTE"]),
                surveyed_access_mode=_optional_text(attribute_values["RACCORDEMENT"]),
                field_evidence_refs=_evidence_refs(planner_input, premise_id, actual_fields),
                unknown_fields=tuple(sorted(unknown_fields)),
            )
        )
    known = [item for item in demands if item.total_demand is not None]
    residential_total = sum(item.residential_demand for item in demands if item.residential_demand is not None)
    commercial_total = sum(item.commercial_demand for item in demands if item.commercial_demand is not None)
    total_demand = sum(item.total_demand for item in known)
    if len(known) == len(demands) and total_demand != 804:
        findings.append(
            _finding(
                "DEMAND_TOTAL_MISMATCH", rule_ref="EJA02-INPUT-BASELINE",
                message="Normalized EJA02 demand does not total 804.",
                action="Reconcile building demands before PBO planning.", field_ref="IMB.NB_LOC_TOT",
            )
        )
    findings_tuple = tuple(findings)
    report = build_stage_review_report(
        stage=AssistedDesignStage.DEMAND_NORMALIZATION,
        findings=findings_tuple,
        metrics={
            "record_count": len(demands),
            "known_total_count": len(known),
            "residential_total": residential_total,
            "commercial_total": commercial_total,
            "total_demand": total_demand,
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
    return DemandNormalizationResult(run, report, findings_tuple, tuple(demands))


def run_eja02_assisted_design(
    scenario: ProjectedSurveyScenario,
    *,
    config_root: Path,
    mvp_config_path: Path,
    generated_at: datetime,
) -> Eja02AssistedDesignResult:
    """Run the in-memory research chain without publishing GIS outputs."""
    from .access_planning import plan_eja02_access_points, plan_eja02_carrier_routes
    from .aggregation import generate_eja02_aggregation_plans
    from .cable_planning import plan_eja02_cable_capacity
    from .final_review import finalize_eja02_option
    from .logical_tree import build_eja02_logical_tree
    from .pbo_planning import plan_eja02_pbos, plan_eja02_service_domain
    from .rule_authority import RuleExecutionContext
    from .rule_registry import load_engineering_rule_registry

    context = RuleExecutionContext(
        mode=RuleExecutionMode.SCENARIO,
        profile_id="MOROCCO_OBSERVED",
        project_id="EJA02-MRJ02",
        scenario_id="eja02_mvp_v1",
    )
    registry = load_engineering_rule_registry(
        Path(config_root) / "engineering_rules" / "base.yaml",
        Path(config_root) / "engineering_rules" / "research" / "morocco_observed.yaml",
        execution_context=context,
    )
    planner_input = Eja02PlannerInput.from_scenario(
        scenario,
        project_id="EJA02-MRJ02",
        execution_mode=RuleExecutionMode.SCENARIO,
        public_source_roles=("SURVEY_INPUT", "EXISTING_RESOURCE"),
    )
    audit = audit_eja02_input(planner_input, rule_digest=registry.digest, generated_at=generated_at)
    demand = normalize_eja02_demands(
        planner_input, audit.stage_run, rule_digest=registry.digest, generated_at=generated_at
    )
    service = plan_eja02_service_domain(
        planner_input, demand, rule_digest=registry.digest, generated_at=generated_at
    )
    pbo = plan_eja02_pbos(
        planner_input, demand, service,
        registry=registry, execution_context=context, generated_at=generated_at,
    )
    common = (audit.stage_run, demand.stage_run, service.stage_run, pbo.stage_run)
    if pbo.stage_run.blocked_reason_codes:
        return Eja02AssistedDesignResult(planner_input, common, (), ())

    options: list[Eja02DesignOption] = []
    for aggregation in generate_eja02_aggregation_plans(
        planner_input, pbo,
        registry=registry, execution_context=context,
        config_path=Path(mvp_config_path), generated_at=generated_at,
    ):
        tree = build_eja02_logical_tree(
            planner_input, pbo, aggregation,
            rule_digest=registry.digest, generated_at=generated_at,
        )
        access = plan_eja02_access_points(
            planner_input, pbo, tree,
            rule_digest=registry.digest, generated_at=generated_at,
        )
        routing = plan_eja02_carrier_routes(
            planner_input, aggregation, access,
            rule_digest=registry.digest, generated_at=generated_at,
        )
        stage_runs = [aggregation.stage_run, tree.stage_run, access.stage_run, routing.stage_run]
        capacity = None
        final_review = None
        if not routing.stage_run.blocked_reason_codes:
            capacity = plan_eja02_cable_capacity(
                planner_input, aggregation, access, routing,
                rule_digest=registry.digest, generated_at=generated_at,
            )
            stage_runs.append(capacity.stage_run)
            if not capacity.stage_run.blocked_reason_codes:
                final_review = finalize_eja02_option(
                    planner_input, routing, capacity,
                    rule_digest=registry.digest, generated_at=generated_at,
                )
                stage_runs.append(final_review.stage_run)
        options.append(Eja02DesignOption(
            aggregation.objective.value, tuple(stage_runs), aggregation, tree,
            access, routing, capacity, final_review,
        ))
    result = Eja02AssistedDesignResult(planner_input, common, tuple(options), ())
    from .option_scoring import score_eja02_options

    return Eja02AssistedDesignResult(
        planner_input, common, tuple(options), score_eja02_options(result)
    )


__all__ = [
    "DemandNormalizationResult",
    "Eja02AssistedDesignResult",
    "Eja02DesignOption",
    "Eja02PlannerInput",
    "InputAuditResult",
    "NormalizedDemand",
    "audit_eja02_input",
    "normalize_eja02_demands",
    "run_eja02_assisted_design",
]
