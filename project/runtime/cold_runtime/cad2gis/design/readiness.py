"""Read-only capability gates for evidence-preserving assisted design."""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from types import MappingProxyType
from typing import Any

import pandas as pd
from shapely.geometry import LineString, MultiLineString

from .crs_evidence import spatial_status_for
from .input_package import DesignInputPackage
from .models import SpatialStatus
from .rule_authority import (
    RuleAuthorityLevel,
    RuleExecutionContext,
    RuleExecutionMode,
    authority_is_allowed,
)
from .rule_registry import (
    EngineeringRuleRegistry,
    RuleEvidenceClass,
    RuleLifecycleStatus,
    RuleRegistryError,
    validate_engineering_rule_registry,
)

REPORT_SCHEMA_VERSION = "1.0"


class DesignReadinessLevel(str, Enum):
    AUDIT_ONLY = "AUDIT_ONLY"
    DEMAND_AND_PARTITION = "DEMAND_AND_PARTITION"
    ROUTE_CANDIDATE = "ROUTE_CANDIDATE"
    FIBRE_DETAIL = "FIBRE_DETAIL"


class ReadinessCheckStatus(str, Enum):
    PASS = "PASS"
    WARNING = "WARNING"
    BLOCKED = "BLOCKED"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class ReadinessSeverity(str, Enum):
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"
    CRITICAL = "CRITICAL"


class ReadinessEvaluationError(ValueError):
    def __init__(self, code: str, message: str = "", **context: Any) -> None:
        self.code = code
        self.message = message or code
        self.context = MappingProxyType(dict(context))
        super().__init__(f"{code}: {self.message}")


@dataclass(frozen=True)
class ReadinessCheckResult:
    check_id: str
    gate: DesignReadinessLevel
    status: ReadinessCheckStatus
    severity: ReadinessSeverity
    message: str
    object_refs: tuple[str, ...] = ()
    field_refs: tuple[str, ...] = ()
    evidence_refs: tuple[str, ...] = ()
    rule_refs: tuple[str, ...] = ()
    remediation: str = ""
    auto_fix_authority: str = "NONE"
    context: Mapping[str, Any] = MappingProxyType({})

    def to_dict(self) -> dict[str, Any]:
        return {
            "check_id": self.check_id,
            "gate": self.gate.value,
            "status": self.status.value,
            "severity": self.severity.value,
            "message": self.message,
            "object_refs": list(self.object_refs),
            "field_refs": list(self.field_refs),
            "evidence_refs": list(self.evidence_refs),
            "rule_refs": list(self.rule_refs),
            "remediation": self.remediation,
            "auto_fix_authority": self.auto_fix_authority,
            "context": dict(self.context),
        }


@dataclass(frozen=True)
class DesignReadinessReport:
    report_schema_version: str
    project_profile: str
    input_manifest_digest: str
    rule_registry_digest: str
    highest_safe_level: DesignReadinessLevel
    gate_statuses: Mapping[str, ReadinessCheckStatus]
    checks: tuple[ReadinessCheckResult, ...]
    leak_findings: tuple[str, ...]
    unknowns: tuple[str, ...]
    execution_mode: str
    formal_engineering_approved: bool
    construction_grade: bool
    nonformal_rule_refs: tuple[str, ...]
    excluded_rule_refs: tuple[str, ...]
    generated_at: datetime

    def to_dict(self, *, include_generated_at: bool = True) -> dict[str, Any]:
        payload = {
            "report_schema_version": self.report_schema_version,
            "project_profile": self.project_profile,
            "input_manifest_digest": self.input_manifest_digest,
            "rule_registry_digest": self.rule_registry_digest,
            "highest_safe_level": self.highest_safe_level.value,
            "gate_statuses": {key: value.value for key, value in self.gate_statuses.items()},
            "checks": [item.to_dict() for item in self.checks],
            "leak_findings": list(self.leak_findings),
            "unknowns": list(self.unknowns),
            "execution_mode": self.execution_mode,
            "formal_engineering_approved": self.formal_engineering_approved,
            "construction_grade": self.construction_grade,
            "nonformal_rule_refs": list(self.nonformal_rule_refs),
            "excluded_rule_refs": list(self.excluded_rule_refs),
        }
        if include_generated_at:
            payload["generated_at"] = self.generated_at.isoformat()
        return payload


_GATE_RANK = {level: index for index, level in enumerate(DesignReadinessLevel)}
_SEVERITY_RANK = {
    ReadinessSeverity.INFO: 0,
    ReadinessSeverity.WARNING: 1,
    ReadinessSeverity.ERROR: 2,
    ReadinessSeverity.CRITICAL: 3,
}


def _manifest_digest(package: DesignInputPackage) -> str:
    manifest = package.manifest
    payload = {
        "manifest_schema_version": manifest.manifest_schema_version,
        "freeze_status": manifest.freeze_status,
        "conversion_run_id": manifest.conversion_run_id,
        "rule_version": manifest.rule_version,
        "project_profile": manifest.project_profile,
        "output_crs": manifest.output_crs,
        "crs_status": manifest.crs_status,
        "layer_counts": dict(manifest.layer_counts),
        "absence_reasons": dict(manifest.absence_reasons),
        "files": [
            {
                "role": item.role,
                "reference": item.reference,
                "sha256": item.sha256,
                "size_bytes": item.size_bytes,
            }
            for item in manifest.files
        ],
    }
    encoded = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest().upper()


def _check(
    check_id: str,
    gate: DesignReadinessLevel,
    status: ReadinessCheckStatus,
    severity: ReadinessSeverity,
    message: str,
    **values: Any,
) -> ReadinessCheckResult:
    return ReadinessCheckResult(
        check_id=check_id,
        gate=gate,
        status=status,
        severity=severity,
        message=message,
        object_refs=tuple(values.get("object_refs", ())),
        field_refs=tuple(values.get("field_refs", ())),
        evidence_refs=tuple(values.get("evidence_refs", ())),
        rule_refs=tuple(values.get("rule_refs", ())),
        remediation=str(values.get("remediation", "")),
        context=MappingProxyType(dict(values.get("context", {}))),
    )


def _ordered(checks: list[ReadinessCheckResult]) -> tuple[ReadinessCheckResult, ...]:
    return tuple(
        sorted(
            checks,
            key=lambda item: (
                _GATE_RANK[item.gate],
                -_SEVERITY_RANK[item.severity],
                item.check_id,
                item.object_refs,
            ),
        )
    )


def _highest_contiguous_gate(
    gate_statuses: Mapping[str, ReadinessCheckStatus]
) -> DesignReadinessLevel:
    highest: DesignReadinessLevel | None = None
    blocked_seen = False
    for level in DesignReadinessLevel:
        status = gate_statuses.get(level.value, ReadinessCheckStatus.BLOCKED)
        if status is ReadinessCheckStatus.PASS:
            if blocked_seen:
                raise ReadinessEvaluationError("NON_CONTIGUOUS_GATES", gate=level.value)
            highest = level
        else:
            blocked_seen = True
    if highest is None:
        raise ReadinessEvaluationError("NON_CONTIGUOUS_GATES", gate="AUDIT_ONLY")
    return highest


def _object_ref(layer: str, row: Mapping[str, Any], index: Any) -> str:
    value = row.get("CODE")
    if value is not None:
        try:
            if not pd.isna(value) and str(value).strip():
                return f"{layer}:{str(value).strip()}"
        except (TypeError, ValueError):
            pass
    return f"{layer}:ROW-{index}"


def _integral(value: Any) -> tuple[str, int | None]:
    if value is None or isinstance(value, bool):
        return ("UNKNOWN", None) if value is None else ("INVALID", None)
    try:
        if pd.isna(value):
            return "UNKNOWN", None
    except (TypeError, ValueError):
        return "INVALID", None
    if isinstance(value, str):
        text = value.strip()
        if not text or text.upper() in {"NR", "UNKNOWN"}:
            return "UNKNOWN", None
        try:
            numeric = float(text)
        except ValueError:
            return "INVALID", None
    elif isinstance(value, (int, float)):
        numeric = float(value)
    else:
        return "INVALID", None
    if not math.isfinite(numeric) or not numeric.is_integer():
        return "INVALID", None
    return "KNOWN", int(numeric)


def _demand_checks(package: DesignInputPackage) -> tuple[list[ReadinessCheckResult], bool, set[str]]:
    frame = package.layers["IMB"]
    if frame.empty:
        return (
            [
                _check(
                    "IMB_DEMAND_UNKNOWN",
                    DesignReadinessLevel.DEMAND_AND_PARTITION,
                    ReadinessCheckStatus.BLOCKED,
                    ReadinessSeverity.ERROR,
                    "No premise demand is available.",
                    remediation="Provide surveyed IMB demand with source evidence.",
                )
            ],
            False,
            {"IMB_DEMAND"},
        )
    checks: list[ReadinessCheckResult] = []
    unknowns: set[str] = set()
    blocked = False
    for index, row in frame.iterrows():
        ref = _object_ref("IMB", row, index)
        values = {
            field: _integral(row.get(field))
            for field in ("NB_LOC_RES", "NB_LOC_PRO", "NB_LOC_TOT")
        }
        states = {field: state for field, (state, _) in values.items()}
        numbers = {field: number for field, (_, number) in values.items()}
        if "INVALID" in states.values():
            blocked = True
            checks.append(
                _check(
                    "IMB_DEMAND_INVALID",
                    DesignReadinessLevel.DEMAND_AND_PARTITION,
                    ReadinessCheckStatus.BLOCKED,
                    ReadinessSeverity.ERROR,
                    "Premise demand contains a non-integral value.",
                    object_refs=(ref,),
                    field_refs=tuple(field for field, state in states.items() if state == "INVALID"),
                    remediation="Confirm the premise demand as non-negative integer counts.",
                )
            )
            continue
        if states["NB_LOC_TOT"] == "UNKNOWN":
            blocked = True
            unknowns.add(f"{ref}.NB_LOC_TOT")
            checks.append(
                _check(
                    "IMB_DEMAND_UNKNOWN",
                    DesignReadinessLevel.DEMAND_AND_PARTITION,
                    ReadinessCheckStatus.BLOCKED,
                    ReadinessSeverity.ERROR,
                    "Premise total demand is unknown.",
                    object_refs=(ref,),
                    field_refs=("IMB.NB_LOC_TOT",),
                    remediation="Survey or confirm total premise demand; NR is not zero.",
                )
            )
            continue
        known_numbers = [number for number in numbers.values() if number is not None]
        if any(number < 0 for number in known_numbers):
            blocked = True
            checks.append(
                _check(
                    "IMB_DEMAND_NEGATIVE",
                    DesignReadinessLevel.DEMAND_AND_PARTITION,
                    ReadinessCheckStatus.BLOCKED,
                    ReadinessSeverity.ERROR,
                    "Premise demand cannot be negative.",
                    object_refs=(ref,),
                    remediation="Correct or confirm the source demand record.",
                )
            )
            continue
        if states["NB_LOC_RES"] == states["NB_LOC_PRO"] == "KNOWN":
            if numbers["NB_LOC_RES"] + numbers["NB_LOC_PRO"] != numbers["NB_LOC_TOT"]:
                blocked = True
                checks.append(
                    _check(
                        "IMB_DEMAND_MISMATCH",
                        DesignReadinessLevel.DEMAND_AND_PARTITION,
                        ReadinessCheckStatus.BLOCKED,
                        ReadinessSeverity.ERROR,
                        "Residential and business demand do not equal total demand.",
                        object_refs=(ref,),
                        field_refs=("IMB.NB_LOC_RES", "IMB.NB_LOC_PRO", "IMB.NB_LOC_TOT"),
                        remediation="Resolve the source demand conflict.",
                    )
                )
        else:
            unknowns.add(f"{ref}.DEMAND_BREAKDOWN")
            checks.append(
                _check(
                    "IMB_DEMAND_BREAKDOWN_UNKNOWN",
                    DesignReadinessLevel.DEMAND_AND_PARTITION,
                    ReadinessCheckStatus.WARNING,
                    ReadinessSeverity.WARNING,
                    "Total demand is known but customer-type breakdown is unknown.",
                    object_refs=(ref,),
                    remediation="Confirm residential/business split before product-specific sizing.",
                )
            )
    if not blocked:
        checks.append(
            _check(
                "IMB_DEMAND_VALID",
                DesignReadinessLevel.DEMAND_AND_PARTITION,
                ReadinessCheckStatus.PASS,
                ReadinessSeverity.INFO,
                "All in-scope premises have usable total demand.",
            )
        )
    return checks, not blocked, unknowns


def _root_checks(
    package: DesignInputPackage,
    registry: EngineeringRuleRegistry,
    execution_context: RuleExecutionContext,
) -> tuple[list[ReadinessCheckResult], bool]:
    frame = package.layers["SITE"]
    roots = [
        _object_ref("SITE", row, index)
        for index, row in frame.iterrows()
        if row.get("geometry") is not None
    ]
    if len(roots) == 1:
        return (
            [
                _check(
                    "ROOT_SITE_UNIQUE",
                    DesignReadinessLevel.DEMAND_AND_PARTITION,
                    ReadinessCheckStatus.PASS,
                    ReadinessSeverity.INFO,
                    "A unique design root is available.",
                    object_refs=tuple(roots),
                )
            ],
            True,
        )
    if not roots:
        candidates = registry.active_rules(
            domain="root_selection",
            gate="DEMAND_AND_PARTITION",
            execution_context=execution_context,
        )
        allowed = any(rule.parameters.get("allow_candidate_selection") is True for rule in candidates)
        if allowed:
            return (
                [
                    _check(
                        "ROOT_SITE_CANDIDATE_REQUIRED",
                        DesignReadinessLevel.DEMAND_AND_PARTITION,
                        ReadinessCheckStatus.WARNING,
                        ReadinessSeverity.WARNING,
                        "No fixed root exists; an explicitly governed candidate must be selected.",
                        rule_refs=tuple(rule.rule_id for rule in candidates),
                        remediation="Review and approve one root candidate before routing.",
                    )
                ],
                True,
            )
        return (
            [
                _check(
                    "ROOT_SITE_MISSING",
                    DesignReadinessLevel.DEMAND_AND_PARTITION,
                    ReadinessCheckStatus.BLOCKED,
                    ReadinessSeverity.ERROR,
                    "No design root or approved root-selection rule is available.",
                    remediation="Provide an NRO/PM root or approve a candidate-selection rule.",
                )
            ],
            False,
        )
    return (
        [
            _check(
                "ROOT_SITE_AMBIGUOUS",
                DesignReadinessLevel.DEMAND_AND_PARTITION,
                ReadinessCheckStatus.BLOCKED,
                ReadinessSeverity.ERROR,
                "Multiple unconstrained design roots are present.",
                object_refs=tuple(sorted(roots)),
                remediation="Provide service ownership or confirm the intended root.",
            )
        ],
        False,
    )


def _has_value(value: Any) -> bool:
    if value is None:
        return False
    try:
        if pd.isna(value):
            return False
    except (TypeError, ValueError):
        return True
    return not isinstance(value, str) or bool(value.strip())


def _leakage_checks(
    package: DesignInputPackage,
    registry: EngineeringRuleRegistry,
    execution_context: RuleExecutionContext,
) -> list[ReadinessCheckResult]:
    checks: list[ReadinessCheckResult] = []
    imb = package.layers["IMB"]
    if "BPE_CODE" in imb.columns:
        refs = tuple(
            sorted(
                _object_ref("IMB", row, index)
                for index, row in imb.iterrows()
                if _has_value(row.get("BPE_CODE"))
            )
        )
        if refs:
            checks.append(
                _check(
                    "TRUTH_LEAK_IMB_BPE_CODE",
                    DesignReadinessLevel.DEMAND_AND_PARTITION,
                    ReadinessCheckStatus.BLOCKED,
                    ReadinessSeverity.CRITICAL,
                    "IMB.BPE_CODE is a design assignment result, not public survey input.",
                    object_refs=refs,
                    field_refs=("IMB.BPE_CODE",),
                    remediation="Mask the field and keep the assignment only in hidden truth.",
                )
            )

    forbidden_roles = {"HIDDEN_TRUTH", "GROUND_TRUTH", "FULL_DESIGN_TRUTH"}
    roles = tuple(
        sorted(
            item.role
            for item in package.manifest.files
            if str(item.role).strip().upper() in forbidden_roles
        )
    )
    if roles:
        checks.append(
            _check(
                "TRUTH_LEAK_FILE_ROLE",
                DesignReadinessLevel.DEMAND_AND_PARTITION,
                ReadinessCheckStatus.BLOCKED,
                ReadinessSeverity.CRITICAL,
                "A hidden/full-design truth file is indexed as runtime input.",
                evidence_refs=roles,
                remediation="Remove hidden truth files from the runtime input manifest.",
            )
        )

    by_id = {rule.rule_id: rule for rule in registry.rules}

    def hidden_dependency(rule_id: str, visiting: set[str]) -> str | None:
        if rule_id in visiting:
            raise ReadinessEvaluationError("INVALID_RULE_REGISTRY", rule_id=rule_id)
        rule = by_id.get(rule_id)
        if rule is None:
            raise ReadinessEvaluationError("INVALID_RULE_REGISTRY", rule_id=rule_id)
        if rule.evidence_class is RuleEvidenceClass.HIDDEN_TRUTH:
            return rule.rule_id
        next_visiting = {*visiting, rule_id}
        for dependency in rule.dependencies:
            found = hidden_dependency(dependency, next_visiting)
            if found is not None:
                return found
        return None

    for rule in registry.active_rules(execution_context=execution_context):
        hidden = hidden_dependency(rule.rule_id, set())
        if hidden is not None and hidden != rule.rule_id:
            checks.append(
                _check(
                    "TRUTH_LEAK_RULE_DEPENDENCY",
                    DesignReadinessLevel.DEMAND_AND_PARTITION,
                    ReadinessCheckStatus.BLOCKED,
                    ReadinessSeverity.CRITICAL,
                    "An active runtime rule depends on hidden truth.",
                    rule_refs=(rule.rule_id, hidden),
                    remediation="Remove the dependency and derive the value from public evidence.",
                )
            )
    return checks


def _upper(value: Any) -> str:
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):
        return ""
    return str(value).strip().upper().replace("-", "_").replace(" ", "_")


def _route_checks(
    package: DesignInputPackage,
    registry: EngineeringRuleRegistry,
    execution_context: RuleExecutionContext,
) -> tuple[list[ReadinessCheckResult], bool]:
    if spatial_status_for(package) is not SpatialStatus.GEOREFERENCED:
        return (
            [
                _check(
                    "CRS_NOT_CONFIRMED",
                    DesignReadinessLevel.ROUTE_CANDIDATE,
                    ReadinessCheckStatus.BLOCKED,
                    ReadinessSeverity.ERROR,
                    "Confirmed metric coordinates are required for route candidates.",
                    field_refs=("INPUT.CRS",),
                    remediation="Confirm source/output CRS and transformation evidence.",
                )
            ],
            False,
        )
    rules = registry.active_rules(
        domain="routing_substrate",
        gate="ROUTE_CANDIDATE",
        execution_context=execution_context,
    )
    if not rules:
        return (
            [
                _check(
                    "ROUTABLE_CARRIER_RULE_MISSING",
                    DesignReadinessLevel.ROUTE_CANDIDATE,
                    ReadinessCheckStatus.BLOCKED,
                    ReadinessSeverity.ERROR,
                    "No active project rule authorizes a routing substrate.",
                    remediation="Confirm a project/profile carrier rule with source evidence.",
                )
            ],
            False,
        )

    conflict_refs: set[str] = set()
    matched_refs: set[str] = set()
    matched_rules: set[str] = set()
    for rule in rules:
        parameters = rule.parameters
        layer = str(parameters.get("target_layer", ""))
        if layer not in package.layers:
            continue
        type_field = str(parameters.get("type_field", ""))
        status_field = str(parameters.get("status_field", ""))
        role_field = str(parameters.get("role_field", ""))
        accepted_types = {_upper(item) for item in parameters.get("accepted_types", ())}
        accepted_statuses = {_upper(item) for item in parameters.get("accepted_statuses", ())}
        accepted_roles = {_upper(item) for item in parameters.get("accepted_roles", ())}
        for index, row in package.layers[layer].iterrows():
            geometry = row.get("geometry")
            if not isinstance(geometry, (LineString, MultiLineString)) or geometry.is_empty:
                continue
            ref = _object_ref(layer, row, index)
            observed_status = _upper(row.get(status_field)) if status_field else ""
            if accepted_types and _upper(row.get(type_field)) not in accepted_types:
                continue
            if accepted_statuses and observed_status not in accepted_statuses:
                if observed_status:
                    conflict_refs.add(ref)
                continue
            if accepted_roles and _upper(row.get(role_field)) not in accepted_roles:
                continue
            matched_refs.add(ref)
            matched_rules.add(rule.rule_id)

    if not matched_refs:
        if conflict_refs:
            return (
                [
                    _check(
                        "ROUTABLE_CARRIER_CONFLICT",
                        DesignReadinessLevel.ROUTE_CANDIDATE,
                        ReadinessCheckStatus.BLOCKED,
                        ReadinessSeverity.ERROR,
                        "Candidate carrier evidence is explicitly conflicting.",
                        object_refs=tuple(sorted(conflict_refs)),
                        rule_refs=tuple(rule.rule_id for rule in rules),
                        remediation="Resolve carrier type/status evidence before routing.",
                    )
                ],
                False,
            )
        return (
            [
                _check(
                    "ROUTABLE_CARRIER_MISSING",
                    DesignReadinessLevel.ROUTE_CANDIDATE,
                    ReadinessCheckStatus.BLOCKED,
                    ReadinessSeverity.ERROR,
                    "No carrier line satisfies the active routing rule.",
                    rule_refs=tuple(rule.rule_id for rule in rules),
                    remediation="Provide a source-confirmed road, duct, pole route, or facade carrier.",
                )
            ],
            False,
        )

    checks = [
        _check(
            "ROUTABLE_CARRIER_AVAILABLE",
            DesignReadinessLevel.ROUTE_CANDIDATE,
            ReadinessCheckStatus.PASS,
            ReadinessSeverity.INFO,
            "At least one source-governed routing carrier is available.",
            object_refs=tuple(sorted(matched_refs)),
            rule_refs=tuple(sorted(matched_rules)),
        )
    ]
    construction = registry.active_rules(
        domain="construction_constraints",
        gate="ROUTE_CANDIDATE",
        execution_context=execution_context,
    )
    constraints_confirmed = any(
        rule.parameters.get("constraints_confirmed") is True for rule in construction
    )
    if not constraints_confirmed:
        checks.append(
            _check(
                "CONSTRUCTION_CONSTRAINTS_UNKNOWN",
                DesignReadinessLevel.ROUTE_CANDIDATE,
                ReadinessCheckStatus.WARNING,
                ReadinessSeverity.WARNING,
                "Route candidates are not construction-approved because constraints are incomplete.",
                remediation="Confirm access rights, crossings, exclusions, and approvals.",
                context={"construction_grade": False},
            )
        )
    return checks, True


def _runtime_rule_usable(rule_id: str, registry: EngineeringRuleRegistry, visiting: set[str]) -> bool:
    if rule_id in visiting:
        raise ReadinessEvaluationError("INVALID_RULE_REGISTRY", rule_id=rule_id)
    by_id = {rule.rule_id: rule for rule in registry.rules}
    rule = by_id.get(rule_id)
    if rule is None or rule.lifecycle_status is not RuleLifecycleStatus.ACTIVE:
        return False
    if rule.evidence_class not in {RuleEvidenceClass.SOURCE_FACT, RuleEvidenceClass.DERIVED_RULE}:
        return False
    if rule.evidence_class is RuleEvidenceClass.DERIVED_RULE:
        return bool(rule.dependencies) and all(
            _runtime_rule_usable(dependency, registry, {*visiting, rule_id})
            for dependency in rule.dependencies
        )
    return True


def _fibre_checks(
    package: DesignInputPackage,
    registry: EngineeringRuleRegistry,
    execution_context: RuleExecutionContext,
) -> tuple[list[ReadinessCheckResult], bool, set[str]]:
    checks: list[ReadinessCheckResult] = []
    unknowns: set[str] = set()
    prerequisite_rules = registry.active_rules(
        domain="fibre_prerequisites",
        gate="FIBRE_DETAIL",
        execution_context=execution_context,
    )
    required_domains: set[str] = set()
    for rule in prerequisite_rules:
        required_domains.update(str(item) for item in rule.parameters.get("required_domains", ()))
    if not required_domains:
        required_domains = {
            "equipment_capacity",
            "splitter_policy",
            "cable_structure",
            "reserve_policy",
            "rack_port_policy",
            "rooted_topology",
        }

    usable_by_domain: dict[str, tuple[Any, ...]] = {}
    for domain in sorted(required_domains):
        usable = tuple(
            rule
            for rule in registry.active_rules(
                domain=domain,
                gate="FIBRE_DETAIL",
                execution_context=execution_context,
            )
            if _runtime_rule_usable(rule.rule_id, registry, set())
        )
        usable_by_domain[domain] = usable
        if not usable:
            checks.append(
                _check(
                    "FIBRE_RULE_DOMAIN_MISSING",
                    DesignReadinessLevel.FIBRE_DETAIL,
                    ReadinessCheckStatus.BLOCKED,
                    ReadinessSeverity.ERROR,
                    "A confirmed fibre-detail rule domain is missing.",
                    remediation="Confirm the project rule before fibre-detail generation.",
                    context={"domain": domain},
                )
            )
    if any(not rules for rules in usable_by_domain.values()):
        return checks, False, unknowns

    required_fields: dict[str, set[str]] = {}
    for rules in usable_by_domain.values():
        for rule in rules:
            configured = rule.parameters.get("required_fields_by_layer", {})
            if not isinstance(configured, Mapping):
                continue
            for layer, fields in configured.items():
                required_fields.setdefault(str(layer), set()).update(str(field) for field in fields)

    unknown_refs: set[str] = set()
    invalid_refs: set[str] = set()
    for layer, fields in sorted(required_fields.items()):
        frame = package.layers.get(layer)
        if frame is None:
            invalid_refs.add(f"{layer}:LAYER_MISSING")
            continue
        for index, row in frame.iterrows():
            if _upper(row.get("DESIGN_INPUT_ROLE")) in {"OUT_OF_SCOPE", "REFERENCE_ONLY"}:
                continue
            object_ref = _object_ref(layer, row, index)
            for field in sorted(fields):
                state, number = _integral(row.get(field))
                reference = f"{object_ref}.{field}"
                if state == "UNKNOWN":
                    unknown_refs.add(reference)
                    unknowns.add(reference)
                elif state == "INVALID" or number is None or number <= 0:
                    invalid_refs.add(reference)
    if unknown_refs:
        checks.append(
            _check(
                "CAPACITY_UNKNOWN",
                DesignReadinessLevel.FIBRE_DETAIL,
                ReadinessCheckStatus.BLOCKED,
                ReadinessSeverity.ERROR,
                "Required equipment or cable capacity is unknown.",
                field_refs=tuple(sorted(unknown_refs)),
                remediation="Confirm capacity from a product catalog or source record.",
            )
        )
    if invalid_refs:
        checks.append(
            _check(
                "CAPACITY_INVALID",
                DesignReadinessLevel.FIBRE_DETAIL,
                ReadinessCheckStatus.BLOCKED,
                ReadinessSeverity.ERROR,
                "Required equipment or cable capacity is not a positive integer.",
                field_refs=tuple(sorted(invalid_refs)),
                remediation="Correct the capacity without replacing unknown values by zero.",
            )
        )

    unresolved = tuple(
        sorted(
            f"{relation.target_layer}:{relation.target_object_code or relation.reference_code}"
            for relation in package.relations
            if _upper(relation.resolution_status)
            in {"DANGLING", "AMBIGUOUS", "UNRESOLVED", "CONFLICT"}
        )
    )
    if unresolved:
        checks.append(
            _check(
                "FIBRE_TOPOLOGY_UNRESOLVED",
                DesignReadinessLevel.FIBRE_DETAIL,
                ReadinessCheckStatus.BLOCKED,
                ReadinessSeverity.ERROR,
                "Explicit upstream topology contains unresolved relations.",
                object_refs=unresolved,
                remediation="Resolve relation identity; do not choose by geometry or code similarity.",
            )
        )
    elif not package.relations:
        checks.append(
            _check(
                "FIBRE_TOPOLOGY_MISSING",
                DesignReadinessLevel.FIBRE_DETAIL,
                ReadinessCheckStatus.BLOCKED,
                ReadinessSeverity.ERROR,
                "No explicit rooted relation is available for fibre detail.",
                remediation="Provide confirmed upstream endpoint relations.",
            )
        )

    blocked = bool(unknown_refs or invalid_refs or unresolved or not package.relations)
    if not blocked:
        checks.append(
            _check(
                "FIBRE_PREREQUISITES_CONFIRMED",
                DesignReadinessLevel.FIBRE_DETAIL,
                ReadinessCheckStatus.PASS,
                ReadinessSeverity.INFO,
                "All registered fibre-detail prerequisites are confirmed.",
                rule_refs=tuple(
                    sorted(rule.rule_id for rules in usable_by_domain.values() for rule in rules)
                ),
            )
        )
    return checks, not blocked, unknowns


def evaluate_design_readiness(
    package: DesignInputPackage,
    registry: EngineeringRuleRegistry,
    execution_context: RuleExecutionContext | None = None,
) -> DesignReadinessReport:
    if not isinstance(package, DesignInputPackage):
        raise TypeError("package must be a DesignInputPackage")
    if not isinstance(registry, EngineeringRuleRegistry):
        raise TypeError("registry must be an EngineeringRuleRegistry")
    context = execution_context or RuleExecutionContext()
    if not isinstance(context, RuleExecutionContext):
        raise TypeError("execution_context must be a RuleExecutionContext")
    try:
        validate_engineering_rule_registry(registry)
    except (RuleRegistryError, TypeError, ValueError) as exc:
        raise ReadinessEvaluationError("INVALID_RULE_REGISTRY") from exc
    if len(registry.digest) != 64:
        raise ReadinessEvaluationError("INVALID_RULE_REGISTRY")

    checks = [
        _check(
            "INPUT_PACKAGE_ACCEPTED",
            DesignReadinessLevel.AUDIT_ONLY,
            ReadinessCheckStatus.PASS,
            ReadinessSeverity.INFO,
            "Frozen input package is available for read-only audit.",
        )
    ]
    demand_results, demand_ready, unknowns = _demand_checks(package)
    checks.extend(demand_results)
    root_results, root_ready = _root_checks(package, registry, context)
    checks.extend(root_results)
    leak_results = _leakage_checks(package, registry, context)
    checks.extend(leak_results)
    demand_gate_ready = demand_ready and root_ready and not leak_results
    route_results: list[ReadinessCheckResult] = []
    route_ready = False
    if demand_gate_ready:
        route_results, route_ready = _route_checks(package, registry, context)
        checks.extend(route_results)
    fibre_results: list[ReadinessCheckResult] = []
    fibre_ready = False
    if route_ready:
        fibre_results, fibre_ready, fibre_unknowns = _fibre_checks(
            package, registry, context
        )
        checks.extend(fibre_results)
        unknowns.update(fibre_unknowns)

    gate_values = {
        "AUDIT_ONLY": ReadinessCheckStatus.PASS,
        "DEMAND_AND_PARTITION": (
            ReadinessCheckStatus.PASS if demand_gate_ready else ReadinessCheckStatus.BLOCKED
        ),
        "ROUTE_CANDIDATE": (
            ReadinessCheckStatus.PASS if route_ready else ReadinessCheckStatus.BLOCKED
        ),
        "FIBRE_DETAIL": (
            ReadinessCheckStatus.PASS if fibre_ready else ReadinessCheckStatus.BLOCKED
        ),
    }
    highest = _highest_contiguous_gate(gate_values)
    gates = MappingProxyType(gate_values)
    active_rules = registry.active_rules(execution_context=context)
    nonformal_refs = tuple(
        sorted(
            f"{rule.rule_id}@{rule.rule_version}"
            for rule in active_rules
            if rule.authority_level is not RuleAuthorityLevel.FORMAL_ENGINEERING
        )
    )
    excluded_refs = tuple(
        sorted(
            f"{rule.rule_id}@{rule.rule_version}"
            for rule in registry.rules
            if rule.lifecycle_status is RuleLifecycleStatus.ACTIVE
            and not authority_is_allowed(rule.authority_level, context)
        )
    )
    formal_approved = (
        context.mode is RuleExecutionMode.FORMAL
        and highest is DesignReadinessLevel.FIBRE_DETAIL
        and not nonformal_refs
    )
    return DesignReadinessReport(
        report_schema_version=REPORT_SCHEMA_VERSION,
        project_profile=package.manifest.project_profile,
        input_manifest_digest=_manifest_digest(package),
        rule_registry_digest=registry.digest,
        highest_safe_level=highest,
        gate_statuses=gates,
        checks=_ordered(checks),
        leak_findings=tuple(sorted({item.check_id for item in leak_results})),
        unknowns=tuple(sorted(unknowns)),
        execution_mode=context.mode.value,
        formal_engineering_approved=formal_approved,
        construction_grade=False,
        nonformal_rule_refs=nonformal_refs,
        excluded_rule_refs=excluded_refs,
        generated_at=datetime.now(timezone.utc),
    )


__all__ = [
    "DesignReadinessLevel",
    "DesignReadinessReport",
    "ReadinessCheckResult",
    "ReadinessCheckStatus",
    "ReadinessEvaluationError",
    "ReadinessSeverity",
    "evaluate_design_readiness",
]
