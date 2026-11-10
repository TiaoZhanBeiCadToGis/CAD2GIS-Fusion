"""Truth-isolated engineering evidence contracts for frozen candidates."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import Enum
from typing import TypeVar

from .candidate_freeze import AssignmentScope, FrozenCandidatePackage
from .stages import StageContractError

EVIDENCE_SCHEMA_VERSION = "1.0"
_FORBIDDEN_VALUE_TOKENS = (
    "BPE_CODE",
    "HIDDEN_TRUTH",
    "TRUTH_HANDLE",
    "NATIVE_RESULT",
    "WKB",
    "GEOMETRY",
)
_EnumT = TypeVar("_EnumT", bound=Enum)


class CapacityEvidenceStatus(str, Enum):
    KNOWN = "KNOWN"
    ASSUMPTION_GATED = "ASSUMPTION_GATED"
    UNKNOWN = "UNKNOWN"


class CandidateDeploymentRole(str, Enum):
    NEW = "NEW"
    REUSED = "REUSED"
    UNKNOWN = "UNKNOWN"


class RouteEvidenceStatus(str, Enum):
    EVIDENCE_BACKED = "EVIDENCE_BACKED"
    REVIEW_GAP = "REVIEW_GAP"
    LOGICAL_ONLY = "LOGICAL_ONLY"
    UNAVAILABLE = "UNAVAILABLE"


class EngineeringFactStatus(str, Enum):
    PASS = "PASS"
    FAIL = "FAIL"
    UNVERIFIABLE = "UNVERIFIABLE"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    ERROR = "ERROR"


def _digest(payload: object) -> str:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest().upper()


def _sha(value: object, field: str) -> str:
    normalized = str(value).strip().upper()
    if not re.fullmatch(r"[0-9A-F]{64}", normalized):
        raise StageContractError("STAGE_DIGEST_INVALID", field=field)
    return normalized


def _forbid_payload(value: str, field: str) -> None:
    upper = value.upper()
    if any(token in upper for token in _FORBIDDEN_VALUE_TOKENS):
        raise StageContractError(
            "CANDIDATE_EVIDENCE_FORBIDDEN_PAYLOAD", field=field
        )


def _text(value: object, field: str, *, forbid_payload: bool = True) -> str:
    if not isinstance(value, str) or not value.strip():
        raise StageContractError("CANDIDATE_EVIDENCE_FIELD_INVALID", field=field)
    normalized = value.strip()
    if forbid_payload:
        _forbid_payload(normalized, field)
    return normalized


def _enum(value: _EnumT | str, kind: type[_EnumT], field: str) -> _EnumT:
    if isinstance(value, kind):
        return value
    try:
        return kind(str(value).strip().upper())
    except (TypeError, ValueError) as exc:
        raise StageContractError(
            "CANDIDATE_EVIDENCE_ENUM_INVALID", field=field
        ) from exc


def _positive_int(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise StageContractError("CANDIDATE_EVIDENCE_VALUE_INVALID", field=field)
    return value


def _nonnegative_int(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise StageContractError("CANDIDATE_EVIDENCE_VALUE_INVALID", field=field)
    return value


def _length(value: object, field: str) -> float | None:
    if value is None:
        return None
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or float(value) < 0.0
    ):
        raise StageContractError("CANDIDATE_EVIDENCE_VALUE_INVALID", field=field)
    return float(value)


def _refs(
    values: object,
    field: str,
    *,
    allow_empty: bool = False,
) -> tuple[str, ...]:
    if not isinstance(values, (tuple, list)):
        raise StageContractError("CANDIDATE_EVIDENCE_FIELD_INVALID", field=field)
    normalized = tuple(sorted({_text(value, field) for value in values}))
    if not normalized and not allow_empty:
        raise StageContractError("CANDIDATE_EVIDENCE_FIELD_INVALID", field=field)
    return normalized


def _validate_fact_digest(record: object, digest: object) -> str:
    normalized = _sha(digest, "fact_digest")
    if normalized != _digest(record):
        raise StageContractError("CANDIDATE_EVIDENCE_DIGEST_MISMATCH")
    return normalized


@dataclass(frozen=True)
class PremiseDemandFact:
    premise_id: str
    expected_demand: int
    demand_authority: str
    source_ref: str
    fact_digest: str

    def _business_record(self) -> dict[str, object]:
        return {
            "premise_id": self.premise_id,
            "expected_demand": self.expected_demand,
            "demand_authority": self.demand_authority,
            "source_ref": self.source_ref,
        }

    def __post_init__(self) -> None:
        object.__setattr__(self, "premise_id", _text(self.premise_id, "premise_id"))
        object.__setattr__(
            self, "expected_demand", _positive_int(self.expected_demand, "expected_demand")
        )
        object.__setattr__(
            self,
            "demand_authority",
            _text(self.demand_authority, "demand_authority"),
        )
        object.__setattr__(self, "source_ref", _text(self.source_ref, "source_ref"))
        object.__setattr__(
            self,
            "fact_digest",
            _validate_fact_digest(self._business_record(), self.fact_digest),
        )

    @classmethod
    def create(
        cls,
        *,
        premise_id: str,
        expected_demand: int,
        demand_authority: str,
        source_ref: str,
    ) -> PremiseDemandFact:
        record = {
            "premise_id": _text(premise_id, "premise_id"),
            "expected_demand": _positive_int(expected_demand, "expected_demand"),
            "demand_authority": _text(demand_authority, "demand_authority"),
            "source_ref": _text(source_ref, "source_ref"),
        }
        return cls(**record, fact_digest=_digest(record))

    def to_record(self) -> dict[str, object]:
        return {**self._business_record(), "fact_digest": self.fact_digest}


@dataclass(frozen=True)
class BoxEngineeringFact:
    box_candidate_id: str
    allocated_demand: int
    capacity: int | None
    capacity_status: CapacityEvidenceStatus
    deployment_role: CandidateDeploymentRole
    served_premise_count: int
    rule_refs: tuple[str, ...]
    fact_digest: str

    def _business_record(self) -> dict[str, object]:
        return {
            "box_candidate_id": self.box_candidate_id,
            "allocated_demand": self.allocated_demand,
            "capacity": self.capacity,
            "capacity_status": self.capacity_status.value,
            "deployment_role": self.deployment_role.value,
            "served_premise_count": self.served_premise_count,
            "rule_refs": list(self.rule_refs),
        }

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "box_candidate_id", _text(self.box_candidate_id, "box_candidate_id")
        )
        object.__setattr__(
            self,
            "allocated_demand",
            _positive_int(self.allocated_demand, "allocated_demand"),
        )
        status = _enum(self.capacity_status, CapacityEvidenceStatus, "capacity_status")
        capacity = (
            None if self.capacity is None else _positive_int(self.capacity, "capacity")
        )
        if (capacity is None) != (status is CapacityEvidenceStatus.UNKNOWN):
            raise StageContractError("CANDIDATE_CAPACITY_STATUS_INVALID")
        object.__setattr__(self, "capacity_status", status)
        object.__setattr__(self, "capacity", capacity)
        object.__setattr__(
            self,
            "deployment_role",
            _enum(self.deployment_role, CandidateDeploymentRole, "deployment_role"),
        )
        object.__setattr__(
            self,
            "served_premise_count",
            _positive_int(self.served_premise_count, "served_premise_count"),
        )
        object.__setattr__(self, "rule_refs", _refs(self.rule_refs, "rule_refs"))
        object.__setattr__(
            self,
            "fact_digest",
            _validate_fact_digest(self._business_record(), self.fact_digest),
        )

    @classmethod
    def create(
        cls,
        *,
        box_candidate_id: str,
        allocated_demand: int,
        capacity: int | None,
        capacity_status: CapacityEvidenceStatus | str,
        deployment_role: CandidateDeploymentRole | str,
        served_premise_count: int,
        rule_refs: tuple[str, ...],
    ) -> BoxEngineeringFact:
        status = _enum(capacity_status, CapacityEvidenceStatus, "capacity_status")
        normalized_capacity = (
            None if capacity is None else _positive_int(capacity, "capacity")
        )
        if (normalized_capacity is None) != (status is CapacityEvidenceStatus.UNKNOWN):
            raise StageContractError("CANDIDATE_CAPACITY_STATUS_INVALID")
        record = {
            "box_candidate_id": _text(box_candidate_id, "box_candidate_id"),
            "allocated_demand": _positive_int(allocated_demand, "allocated_demand"),
            "capacity": normalized_capacity,
            "capacity_status": status.value,
            "deployment_role": _enum(
                deployment_role, CandidateDeploymentRole, "deployment_role"
            ).value,
            "served_premise_count": _positive_int(
                served_premise_count, "served_premise_count"
            ),
            "rule_refs": list(_refs(rule_refs, "rule_refs")),
        }
        return cls(
            box_candidate_id=str(record["box_candidate_id"]),
            allocated_demand=int(record["allocated_demand"]),
            capacity=normalized_capacity,
            capacity_status=status,
            deployment_role=CandidateDeploymentRole(str(record["deployment_role"])),
            served_premise_count=int(record["served_premise_count"]),
            rule_refs=tuple(record["rule_refs"]),
            fact_digest=_digest(record),
        )

    def to_record(self) -> dict[str, object]:
        return {**self._business_record(), "fact_digest": self.fact_digest}


@dataclass(frozen=True)
class RouteEngineeringFact:
    route_id: str
    box_candidate_id: str
    route_status: RouteEvidenceStatus
    carrier_length_m: float | None
    access_gap_length_m: float | None
    root_reachable: bool | None
    reuse_length_m: float | None
    new_length_m: float | None
    source_refs: tuple[str, ...]
    rule_refs: tuple[str, ...]
    fact_digest: str

    def _business_record(self) -> dict[str, object]:
        return {
            "route_id": self.route_id,
            "box_candidate_id": self.box_candidate_id,
            "route_status": self.route_status.value,
            "carrier_length_m": self.carrier_length_m,
            "access_gap_length_m": self.access_gap_length_m,
            "root_reachable": self.root_reachable,
            "reuse_length_m": self.reuse_length_m,
            "new_length_m": self.new_length_m,
            "source_refs": list(self.source_refs),
            "rule_refs": list(self.rule_refs),
        }

    def __post_init__(self) -> None:
        object.__setattr__(self, "route_id", _text(self.route_id, "route_id"))
        object.__setattr__(
            self, "box_candidate_id", _text(self.box_candidate_id, "box_candidate_id")
        )
        status = _enum(self.route_status, RouteEvidenceStatus, "route_status")
        object.__setattr__(self, "route_status", status)
        for field in (
            "carrier_length_m",
            "access_gap_length_m",
            "reuse_length_m",
            "new_length_m",
        ):
            object.__setattr__(self, field, _length(getattr(self, field), field))
        if self.root_reachable is not None and not isinstance(self.root_reachable, bool):
            raise StageContractError(
                "CANDIDATE_EVIDENCE_VALUE_INVALID", field="root_reachable"
            )
        if status is RouteEvidenceStatus.UNAVAILABLE and any(
            value is not None
            for value in (
                self.carrier_length_m,
                self.access_gap_length_m,
                self.root_reachable,
                self.reuse_length_m,
                self.new_length_m,
            )
        ):
            raise StageContractError("CANDIDATE_ROUTE_STATUS_INVALID")
        object.__setattr__(
            self, "source_refs", _refs(self.source_refs, "source_refs")
        )
        object.__setattr__(self, "rule_refs", _refs(self.rule_refs, "rule_refs"))
        object.__setattr__(
            self,
            "fact_digest",
            _validate_fact_digest(self._business_record(), self.fact_digest),
        )

    @classmethod
    def create(
        cls,
        *,
        route_id: str,
        box_candidate_id: str,
        route_status: RouteEvidenceStatus | str,
        carrier_length_m: float | None,
        access_gap_length_m: float | None,
        root_reachable: bool | None,
        reuse_length_m: float | None,
        new_length_m: float | None,
        source_refs: tuple[str, ...],
        rule_refs: tuple[str, ...],
    ) -> RouteEngineeringFact:
        status = _enum(route_status, RouteEvidenceStatus, "route_status")
        lengths = {
            "carrier_length_m": _length(carrier_length_m, "carrier_length_m"),
            "access_gap_length_m": _length(access_gap_length_m, "access_gap_length_m"),
            "reuse_length_m": _length(reuse_length_m, "reuse_length_m"),
            "new_length_m": _length(new_length_m, "new_length_m"),
        }
        if root_reachable is not None and not isinstance(root_reachable, bool):
            raise StageContractError(
                "CANDIDATE_EVIDENCE_VALUE_INVALID", field="root_reachable"
            )
        if status is RouteEvidenceStatus.UNAVAILABLE and any(
            value is not None for value in (*lengths.values(), root_reachable)
        ):
            raise StageContractError("CANDIDATE_ROUTE_STATUS_INVALID")
        record = {
            "route_id": _text(route_id, "route_id"),
            "box_candidate_id": _text(box_candidate_id, "box_candidate_id"),
            "route_status": status.value,
            **lengths,
            "root_reachable": root_reachable,
            "source_refs": list(_refs(source_refs, "source_refs")),
            "rule_refs": list(_refs(rule_refs, "rule_refs")),
        }
        return cls(
            route_id=str(record["route_id"]),
            box_candidate_id=str(record["box_candidate_id"]),
            route_status=status,
            carrier_length_m=lengths["carrier_length_m"],
            access_gap_length_m=lengths["access_gap_length_m"],
            root_reachable=root_reachable,
            reuse_length_m=lengths["reuse_length_m"],
            new_length_m=lengths["new_length_m"],
            source_refs=tuple(record["source_refs"]),
            rule_refs=tuple(record["rule_refs"]),
            fact_digest=_digest(record),
        )

    def to_record(self) -> dict[str, object]:
        return {**self._business_record(), "fact_digest": self.fact_digest}


@dataclass(frozen=True)
class FibreEngineeringSummary:
    required_service_units: int
    capacity_requirement_count: int
    selected_capacity_count: int
    demand_slot_count: int
    allocated_fibre_count: int
    reserved_fibre_count: int
    upstream_occupancy_resolved: bool
    product_structure_confirmed: bool
    rule_refs: tuple[str, ...]
    fact_digest: str

    def _business_record(self) -> dict[str, object]:
        return {
            "required_service_units": self.required_service_units,
            "capacity_requirement_count": self.capacity_requirement_count,
            "selected_capacity_count": self.selected_capacity_count,
            "demand_slot_count": self.demand_slot_count,
            "allocated_fibre_count": self.allocated_fibre_count,
            "reserved_fibre_count": self.reserved_fibre_count,
            "upstream_occupancy_resolved": self.upstream_occupancy_resolved,
            "product_structure_confirmed": self.product_structure_confirmed,
            "rule_refs": list(self.rule_refs),
        }

    @staticmethod
    def _normalize(
        *,
        required_service_units: object,
        capacity_requirement_count: object,
        selected_capacity_count: object,
        demand_slot_count: object,
        allocated_fibre_count: object,
        reserved_fibre_count: object,
        upstream_occupancy_resolved: object,
        product_structure_confirmed: object,
        rule_refs: object,
    ) -> dict[str, object]:
        record = {
            "required_service_units": _positive_int(
                required_service_units, "required_service_units"
            ),
            "capacity_requirement_count": _positive_int(
                capacity_requirement_count, "capacity_requirement_count"
            ),
            "selected_capacity_count": _nonnegative_int(
                selected_capacity_count, "selected_capacity_count"
            ),
            "demand_slot_count": _nonnegative_int(
                demand_slot_count, "demand_slot_count"
            ),
            "allocated_fibre_count": _nonnegative_int(
                allocated_fibre_count, "allocated_fibre_count"
            ),
            "reserved_fibre_count": _nonnegative_int(
                reserved_fibre_count, "reserved_fibre_count"
            ),
            "upstream_occupancy_resolved": upstream_occupancy_resolved,
            "product_structure_confirmed": product_structure_confirmed,
            "rule_refs": list(_refs(rule_refs, "rule_refs")),
        }
        if not isinstance(upstream_occupancy_resolved, bool) or not isinstance(
            product_structure_confirmed, bool
        ):
            raise StageContractError("CANDIDATE_FIBRE_SUMMARY_INVALID")
        if (
            record["selected_capacity_count"] > record["capacity_requirement_count"]
            or record["demand_slot_count"] != record["required_service_units"]
            or record["reserved_fibre_count"] > record["allocated_fibre_count"]
        ):
            raise StageContractError("CANDIDATE_FIBRE_SUMMARY_INVALID")
        return record

    def __post_init__(self) -> None:
        record = self._normalize(
            required_service_units=self.required_service_units,
            capacity_requirement_count=self.capacity_requirement_count,
            selected_capacity_count=self.selected_capacity_count,
            demand_slot_count=self.demand_slot_count,
            allocated_fibre_count=self.allocated_fibre_count,
            reserved_fibre_count=self.reserved_fibre_count,
            upstream_occupancy_resolved=self.upstream_occupancy_resolved,
            product_structure_confirmed=self.product_structure_confirmed,
            rule_refs=self.rule_refs,
        )
        object.__setattr__(self, "rule_refs", tuple(record["rule_refs"]))
        object.__setattr__(
            self,
            "fact_digest",
            _validate_fact_digest(self._business_record(), self.fact_digest),
        )

    @classmethod
    def create(
        cls,
        *,
        required_service_units: int,
        capacity_requirement_count: int,
        selected_capacity_count: int,
        demand_slot_count: int,
        allocated_fibre_count: int,
        reserved_fibre_count: int,
        upstream_occupancy_resolved: bool,
        product_structure_confirmed: bool,
        rule_refs: tuple[str, ...],
    ) -> FibreEngineeringSummary:
        record = cls._normalize(
            required_service_units=required_service_units,
            capacity_requirement_count=capacity_requirement_count,
            selected_capacity_count=selected_capacity_count,
            demand_slot_count=demand_slot_count,
            allocated_fibre_count=allocated_fibre_count,
            reserved_fibre_count=reserved_fibre_count,
            upstream_occupancy_resolved=upstream_occupancy_resolved,
            product_structure_confirmed=product_structure_confirmed,
            rule_refs=rule_refs,
        )
        return cls(
            required_service_units=int(record["required_service_units"]),
            capacity_requirement_count=int(record["capacity_requirement_count"]),
            selected_capacity_count=int(record["selected_capacity_count"]),
            demand_slot_count=int(record["demand_slot_count"]),
            allocated_fibre_count=int(record["allocated_fibre_count"]),
            reserved_fibre_count=int(record["reserved_fibre_count"]),
            upstream_occupancy_resolved=bool(record["upstream_occupancy_resolved"]),
            product_structure_confirmed=bool(record["product_structure_confirmed"]),
            rule_refs=tuple(record["rule_refs"]),
            fact_digest=_digest(record),
        )

    def to_record(self) -> dict[str, object]:
        return {**self._business_record(), "fact_digest": self.fact_digest}


@dataclass(frozen=True)
class EngineeringConstraintFact:
    code: str
    status: EngineeringFactStatus
    hard_constraint: bool
    rule_refs: tuple[str, ...]
    object_refs: tuple[str, ...]
    basis: str
    fact_digest: str

    def _business_record(self) -> dict[str, object]:
        return {
            "code": self.code,
            "status": self.status.value,
            "hard_constraint": self.hard_constraint,
            "rule_refs": list(self.rule_refs),
            "object_refs": list(self.object_refs),
            "basis": self.basis,
        }

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "code", _text(self.code, "code", forbid_payload=False)
        )
        object.__setattr__(
            self, "status", _enum(self.status, EngineeringFactStatus, "status")
        )
        if not isinstance(self.hard_constraint, bool):
            raise StageContractError(
                "CANDIDATE_EVIDENCE_VALUE_INVALID", field="hard_constraint"
            )
        object.__setattr__(self, "rule_refs", _refs(self.rule_refs, "rule_refs"))
        object.__setattr__(
            self,
            "object_refs",
            _refs(self.object_refs, "object_refs", allow_empty=True),
        )
        object.__setattr__(self, "basis", _text(self.basis, "basis"))
        object.__setattr__(
            self,
            "fact_digest",
            _validate_fact_digest(self._business_record(), self.fact_digest),
        )

    @classmethod
    def create(
        cls,
        *,
        code: str,
        status: EngineeringFactStatus | str,
        hard_constraint: bool,
        rule_refs: tuple[str, ...],
        object_refs: tuple[str, ...],
        basis: str,
    ) -> EngineeringConstraintFact:
        if not isinstance(hard_constraint, bool):
            raise StageContractError(
                "CANDIDATE_EVIDENCE_VALUE_INVALID", field="hard_constraint"
            )
        normalized_status = _enum(status, EngineeringFactStatus, "status")
        record = {
            "code": _text(code, "code", forbid_payload=False),
            "status": normalized_status.value,
            "hard_constraint": hard_constraint,
            "rule_refs": list(_refs(rule_refs, "rule_refs")),
            "object_refs": list(_refs(object_refs, "object_refs", allow_empty=True)),
            "basis": _text(basis, "basis"),
        }
        return cls(
            code=str(record["code"]),
            status=normalized_status,
            hard_constraint=hard_constraint,
            rule_refs=tuple(record["rule_refs"]),
            object_refs=tuple(record["object_refs"]),
            basis=str(record["basis"]),
            fact_digest=_digest(record),
        )

    def to_record(self) -> dict[str, object]:
        return {**self._business_record(), "fact_digest": self.fact_digest}


def _fact_tuple(
    values: object,
    kind: type,
    field: str,
    *,
    allow_empty: bool = False,
) -> tuple:
    if not isinstance(values, (tuple, list)) or not all(
        isinstance(value, kind) for value in values
    ):
        raise StageContractError("CANDIDATE_EVIDENCE_FIELD_INVALID", field=field)
    result = tuple(values)
    if not result and not allow_empty:
        raise StageContractError("CANDIDATE_EVIDENCE_FIELD_INVALID", field=field)
    return result


@dataclass(frozen=True)
class CandidateEngineeringSnapshot:
    adapter_id: str
    project_id: str
    scenario_id: str
    public_digest: str
    option_key: str
    detail_level: str
    assignment_scope: AssignmentScope
    candidate_package_digest: str
    premise_demands: tuple[PremiseDemandFact, ...]
    boxes: tuple[BoxEngineeringFact, ...]
    routes: tuple[RouteEngineeringFact, ...]
    constraints: tuple[EngineeringConstraintFact, ...]
    fibre_summary: FibreEngineeringSummary | None
    missing_input_codes: tuple[str, ...]
    construction_grade: bool
    snapshot_digest: str
    schema_version: str = EVIDENCE_SCHEMA_VERSION

    def _business_record(self) -> dict[str, object]:
        return {
            "schema_version": EVIDENCE_SCHEMA_VERSION,
            "adapter_id": self.adapter_id,
            "project_id": self.project_id,
            "scenario_id": self.scenario_id,
            "public_digest": self.public_digest,
            "option_key": self.option_key,
            "detail_level": self.detail_level,
            "assignment_scope": self.assignment_scope.value,
            "candidate_package_digest": self.candidate_package_digest,
            "premise_demands": [item.to_record() for item in self.premise_demands],
            "boxes": [item.to_record() for item in self.boxes],
            "routes": [item.to_record() for item in self.routes],
            "constraints": [item.to_record() for item in self.constraints],
            "fibre_summary": (
                None if self.fibre_summary is None else self.fibre_summary.to_record()
            ),
            "missing_input_codes": list(self.missing_input_codes),
            "construction_grade": False,
        }

    def __post_init__(self) -> None:
        if self.schema_version != EVIDENCE_SCHEMA_VERSION:
            raise StageContractError("CANDIDATE_EVIDENCE_SCHEMA_INVALID")
        for field in (
            "adapter_id",
            "project_id",
            "scenario_id",
            "option_key",
            "detail_level",
        ):
            object.__setattr__(self, field, _text(getattr(self, field), field))
        object.__setattr__(self, "public_digest", _sha(self.public_digest, "public_digest"))
        object.__setattr__(
            self,
            "candidate_package_digest",
            _sha(self.candidate_package_digest, "candidate_package_digest"),
        )
        try:
            scope = (
                self.assignment_scope
                if isinstance(self.assignment_scope, AssignmentScope)
                else AssignmentScope(str(self.assignment_scope).strip().upper())
            )
        except (TypeError, ValueError) as exc:
            raise StageContractError(
                "CANDIDATE_EVIDENCE_ENUM_INVALID", field="assignment_scope"
            ) from exc
        object.__setattr__(self, "assignment_scope", scope)
        premises = tuple(
            sorted(
                _fact_tuple(self.premise_demands, PremiseDemandFact, "premise_demands"),
                key=lambda item: item.premise_id,
            )
        )
        boxes = tuple(
            sorted(
                _fact_tuple(self.boxes, BoxEngineeringFact, "boxes"),
                key=lambda item: item.box_candidate_id,
            )
        )
        routes = tuple(
            sorted(
                _fact_tuple(
                    self.routes, RouteEngineeringFact, "routes", allow_empty=True
                ),
                key=lambda item: (item.route_id, item.box_candidate_id),
            )
        )
        constraints = tuple(
            sorted(
                _fact_tuple(
                    self.constraints,
                    EngineeringConstraintFact,
                    "constraints",
                    allow_empty=True,
                ),
                key=lambda item: (item.code, item.object_refs, item.status.value),
            )
        )
        premise_ids = [item.premise_id for item in premises]
        box_ids = [item.box_candidate_id for item in boxes]
        route_ids = [(item.route_id, item.box_candidate_id) for item in routes]
        if len(premise_ids) != len(set(premise_ids)):
            raise StageContractError("CANDIDATE_EVIDENCE_DUPLICATE")
        if len(box_ids) != len(set(box_ids)):
            raise StageContractError("CANDIDATE_EVIDENCE_DUPLICATE")
        if len(route_ids) != len(set(route_ids)):
            raise StageContractError("CANDIDATE_EVIDENCE_DUPLICATE")
        seen_constraints: dict[tuple[str, tuple[str, ...]], EngineeringConstraintFact] = {}
        for item in constraints:
            key = (item.code, item.object_refs)
            if key in seen_constraints:
                if seen_constraints[key].to_record() == item.to_record():
                    raise StageContractError("CANDIDATE_EVIDENCE_DUPLICATE")
                raise StageContractError("CANDIDATE_CONSTRAINT_CONFLICT")
            seen_constraints[key] = item
        known_boxes = set(box_ids)
        if any(item.box_candidate_id not in known_boxes for item in routes):
            raise StageContractError("CANDIDATE_EVIDENCE_REFERENCE_INVALID")
        if self.fibre_summary is not None and not isinstance(
            self.fibre_summary, FibreEngineeringSummary
        ):
            raise StageContractError(
                "CANDIDATE_EVIDENCE_FIELD_INVALID", field="fibre_summary"
            )
        missing = _refs(
            self.missing_input_codes, "missing_input_codes", allow_empty=True
        )
        if self.construction_grade:
            raise StageContractError("CONSTRUCTION_GRADE_FORBIDDEN")
        object.__setattr__(self, "premise_demands", premises)
        object.__setattr__(self, "boxes", boxes)
        object.__setattr__(self, "routes", routes)
        object.__setattr__(self, "constraints", constraints)
        object.__setattr__(self, "missing_input_codes", missing)
        object.__setattr__(self, "construction_grade", False)
        digest = _sha(self.snapshot_digest, "snapshot_digest")
        if digest != _digest(self._business_record()):
            raise StageContractError("CANDIDATE_EVIDENCE_DIGEST_MISMATCH")
        object.__setattr__(self, "snapshot_digest", digest)

    @classmethod
    def create(
        cls,
        *,
        adapter_id: str,
        project_id: str,
        scenario_id: str,
        public_digest: str,
        option_key: str,
        detail_level: str,
        assignment_scope: AssignmentScope | str,
        candidate_package_digest: str,
        premise_demands: tuple[PremiseDemandFact, ...],
        boxes: tuple[BoxEngineeringFact, ...],
        routes: tuple[RouteEngineeringFact, ...],
        constraints: tuple[EngineeringConstraintFact, ...],
        fibre_summary: FibreEngineeringSummary | None,
        missing_input_codes: tuple[str, ...],
    ) -> CandidateEngineeringSnapshot:
        try:
            scope = (
                assignment_scope
                if isinstance(assignment_scope, AssignmentScope)
                else AssignmentScope(str(assignment_scope).strip().upper())
            )
        except (TypeError, ValueError) as exc:
            raise StageContractError(
                "CANDIDATE_EVIDENCE_ENUM_INVALID", field="assignment_scope"
            ) from exc
        ordered_premises = tuple(sorted(premise_demands, key=lambda item: item.premise_id))
        ordered_boxes = tuple(sorted(boxes, key=lambda item: item.box_candidate_id))
        ordered_routes = tuple(
            sorted(routes, key=lambda item: (item.route_id, item.box_candidate_id))
        )
        ordered_constraints = tuple(
            sorted(
                constraints,
                key=lambda item: (item.code, item.object_refs, item.status.value),
            )
        )
        record = {
            "schema_version": EVIDENCE_SCHEMA_VERSION,
            "adapter_id": _text(adapter_id, "adapter_id"),
            "project_id": _text(project_id, "project_id"),
            "scenario_id": _text(scenario_id, "scenario_id"),
            "public_digest": _sha(public_digest, "public_digest"),
            "option_key": _text(option_key, "option_key"),
            "detail_level": _text(detail_level, "detail_level"),
            "assignment_scope": scope.value,
            "candidate_package_digest": _sha(
                candidate_package_digest, "candidate_package_digest"
            ),
            "premise_demands": [item.to_record() for item in ordered_premises],
            "boxes": [item.to_record() for item in ordered_boxes],
            "routes": [item.to_record() for item in ordered_routes],
            "constraints": [item.to_record() for item in ordered_constraints],
            "fibre_summary": (
                None if fibre_summary is None else fibre_summary.to_record()
            ),
            "missing_input_codes": list(
                _refs(missing_input_codes, "missing_input_codes", allow_empty=True)
            ),
            "construction_grade": False,
        }
        return cls(
            adapter_id=str(record["adapter_id"]),
            project_id=str(record["project_id"]),
            scenario_id=str(record["scenario_id"]),
            public_digest=str(record["public_digest"]),
            option_key=str(record["option_key"]),
            detail_level=str(record["detail_level"]),
            assignment_scope=scope,
            candidate_package_digest=str(record["candidate_package_digest"]),
            premise_demands=ordered_premises,
            boxes=ordered_boxes,
            routes=ordered_routes,
            constraints=ordered_constraints,
            fibre_summary=fibre_summary,
            missing_input_codes=tuple(record["missing_input_codes"]),
            construction_grade=False,
            snapshot_digest=_digest(record),
        )

    def to_record(self) -> dict[str, object]:
        return {**self._business_record(), "snapshot_digest": self.snapshot_digest}


def _option_name(option: object) -> str:
    if hasattr(option, "option_key"):
        return str(option.option_key)
    objective = getattr(option, "objective", "")
    return str(getattr(objective, "value", objective))


def _select_option(options: Iterable[object], option_key: str) -> object:
    matches = [item for item in options if _option_name(item) == option_key]
    if len(matches) != 1:
        raise StageContractError("CANDIDATE_EVIDENCE_OPTION_INVALID")
    return matches[0]


def _planner_input(native: object) -> object:
    base = getattr(native, "base", native)
    planner_input = getattr(base, "planner_input", None)
    if planner_input is None:
        raise StageContractError("CANDIDATE_EVIDENCE_SCOPE_MISMATCH")
    return planner_input


def _verify_freeze_scope(result: object, package: FrozenCandidatePackage) -> None:
    from .unified_pipeline import UnifiedAssistedDesignResult

    if not isinstance(result, UnifiedAssistedDesignResult):
        raise StageContractError("CANDIDATE_UNIFIED_RESULT_REQUIRED")
    if not isinstance(package, FrozenCandidatePackage):
        raise StageContractError("CANDIDATE_PACKAGE_REQUIRED")
    if package.package_digest != _digest(package._business_record()):
        raise StageContractError("CANDIDATE_FREEZE_DIGEST_MISMATCH")
    expected = (
        result.adapter_id,
        result.request.project_id,
        result.request.scenario.scenario_id,
        result.public_digest,
        result.request.detail_level.value,
    )
    actual = (
        package.adapter_id,
        package.project_id,
        package.scenario_id,
        package.public_digest,
        package.detail_level,
    )
    if actual != expected:
        raise StageContractError("CANDIDATE_EVIDENCE_SCOPE_MISMATCH")
    planner_input = _planner_input(result.native_result)
    if (
        getattr(planner_input, "public_digest", None) != result.public_digest
        or getattr(planner_input, "scenario_id", None) != package.scenario_id
        or getattr(planner_input, "project_id", None) != package.project_id
    ):
        raise StageContractError("CANDIDATE_EVIDENCE_SCOPE_MISMATCH")


def _assignment_ledgers(
    package: FrozenCandidatePackage,
) -> tuple[dict[str, int], dict[str, tuple[int, int]]]:
    by_premise: dict[str, int] = defaultdict(int)
    by_box_demand: dict[str, int] = defaultdict(int)
    by_box_premises: dict[str, set[str]] = defaultdict(set)
    for item in package.assignments:
        by_premise[item.premise_id] += item.allocated_demand
        by_box_demand[item.box_candidate_id] += item.allocated_demand
        by_box_premises[item.box_candidate_id].add(item.premise_id)
    by_box = {
        box_id: (demand, len(by_box_premises[box_id]))
        for box_id, demand in by_box_demand.items()
    }
    return dict(by_premise), by_box


def _demand_facts(
    project_id: str,
    native: object,
    package: FrozenCandidatePackage,
) -> tuple[PremiseDemandFact, ...]:
    expected: dict[str, int] = {}
    if project_id == "EJA02-MRJ02":
        frame = native.planner_input.public_layers["IMB"]
        for _, row in frame.iterrows():
            premise_id = str(row.get("CODE") or "").strip()
            demand = row.get("NB_LOC_TOT")
            if not premise_id or isinstance(demand, bool):
                raise StageContractError("CANDIDATE_EVIDENCE_DEMAND_INVALID")
            expected[premise_id] = int(demand)
    else:
        base = getattr(native, "base", native)
        for item in base.demand.target_demands:
            demand = getattr(item, "total_demand", None)
            if isinstance(demand, bool) or demand is None:
                raise StageContractError("CANDIDATE_EVIDENCE_DEMAND_INVALID")
            expected[str(item.premise_id)] = int(demand)
    assigned, _ = _assignment_ledgers(package)
    if assigned != expected:
        raise StageContractError("CANDIDATE_EVIDENCE_DEMAND_MISMATCH")
    return tuple(
        PremiseDemandFact.create(
            premise_id=premise_id,
            expected_demand=demand,
            demand_authority="SOURCE_FACT",
            source_ref=f"IMB:{premise_id}:NB_LOC_TOT",
        )
        for premise_id, demand in sorted(expected.items())
    )


def _pbo_objects(option: object) -> dict[str, object]:
    return {
        str(item.candidate_id): item
        for item in getattr(option, "candidate_objects", ())
        if getattr(item, "feature_type", "") == "BOITE"
        and str(getattr(item, "attributes", {}).get("TYPE", "")).upper() == "PBO"
    }


def _box_fact(
    box_id: str,
    item: object,
    allocation: tuple[int, int],
    *,
    rule_ref: str | None = None,
) -> BoxEngineeringFact:
    attributes = getattr(item, "attributes", {})
    allocated, served = allocation
    if int(attributes.get("allocated_demand", -1)) != allocated:
        raise StageContractError("CANDIDATE_EVIDENCE_BOX_ALLOCATION_MISMATCH")
    capacity = attributes.get("capacity")
    if isinstance(capacity, bool) or not isinstance(capacity, int):
        raise StageContractError("CANDIDATE_EVIDENCE_CAPACITY_INVALID")
    resolved_rule = rule_ref or f"{item.generation_rule}@{item.rule_version}"
    return BoxEngineeringFact.create(
        box_candidate_id=box_id,
        allocated_demand=allocated,
        capacity=capacity,
        capacity_status="ASSUMPTION_GATED",
        deployment_role="NEW",
        served_premise_count=served,
        rule_refs=(resolved_rule,),
    )


def _source_refs(attributes: Mapping[str, object]) -> tuple[str, ...]:
    values = tuple(attributes.get("source_object_ids", ())) + tuple(
        attributes.get("support_ids", ())
    )
    return tuple(sorted({f"PUBLIC_RESOURCE:{value}" for value in values})) or (
        "PUBLIC_RESOURCE:EVIDENCED_CARRIER",
    )


def _eja02_facts(
    native: object,
    package: FrozenCandidatePackage,
) -> tuple[
    tuple[BoxEngineeringFact, ...],
    tuple[RouteEngineeringFact, ...],
    tuple[object, ...],
    tuple[object, ...],
]:
    option = _select_option(native.options, package.option_key)
    _, allocations = _assignment_ledgers(package)
    access_by_pbo = {
        str(item.attributes.get("pbo_candidate_id")): item
        for item in option.access.candidate_objects
    }
    if set(access_by_pbo) != set(allocations):
        raise StageContractError("CANDIDATE_EVIDENCE_BOX_SET_MISMATCH")
    boxes = tuple(
        _box_fact(
            box_id,
            access_by_pbo[box_id],
            allocation,
            rule_ref="MRC-EJA02-PBO12-001@1.0.0",
        )
        for box_id, allocation in sorted(allocations.items())
    )
    parent_by_pbo = {
        str(item.target_object_id): str(item.source_object_id)
        for item in option.logical_tree.candidate_relations
        if str(item.relation_type) == "AGGREGATES_PBO"
    }
    routes_by_bpe = {
        str(item.attributes.get("bpe_candidate_id")): item
        for item in option.routing.candidate_objects
    }
    reachable = int(option.logical_tree.report.metrics.get("reachable_pbo_count", -1)) == len(
        allocations
    )
    routes: list[RouteEngineeringFact] = []
    for box_id in sorted(allocations):
        bpe_id = parent_by_pbo.get(box_id)
        route = routes_by_bpe.get(str(bpe_id))
        if bpe_id is None or route is None:
            routes.append(
                RouteEngineeringFact.create(
                    route_id=f"EJA02:{box_id}:PUBLIC_ROUTE_UNAVAILABLE",
                    box_candidate_id=box_id,
                    route_status="UNAVAILABLE",
                    carrier_length_m=None,
                    access_gap_length_m=None,
                    root_reachable=None,
                    reuse_length_m=None,
                    new_length_m=None,
                    source_refs=("PUBLIC_ROUTE_INPUT:UNAVAILABLE",),
                    rule_refs=("SHARED-ROUTE-EVIDENCE-001",),
                )
            )
            continue
        attributes = route.attributes
        carrier = float(attributes["length_m"])
        access_gap = float(attributes["root_access_gap_m"]) + float(
            attributes["bpe_access_gap_m"]
        )
        routes.append(
            RouteEngineeringFact.create(
                route_id=str(route.candidate_id),
                box_candidate_id=box_id,
                route_status="REVIEW_GAP",
                carrier_length_m=carrier,
                access_gap_length_m=access_gap,
                root_reachable=reachable,
                reuse_length_m=carrier,
                new_length_m=None,
                source_refs=_source_refs(attributes),
                rule_refs=(
                    f"{route.generation_rule}@{route.rule_version}",
                ),
            )
        )
    components = (
        option.aggregation,
        option.logical_tree,
        option.access,
        option.routing,
        option.capacity,
        option.final_review,
    )
    evidence_objects = tuple(access_by_pbo.values()) + tuple(
        option.routing.candidate_objects
    )
    return boxes, tuple(routes), components, evidence_objects


def _hca_access_facts(
    option: object,
    package: FrozenCandidatePackage,
    *,
    base_routes_unavailable: bool,
) -> tuple[
    tuple[BoxEngineeringFact, ...],
    tuple[RouteEngineeringFact, ...],
    tuple[object, ...],
]:
    _, allocations = _assignment_ledgers(package)
    pbo_by_id = _pbo_objects(option)
    if set(pbo_by_id) != set(allocations):
        raise StageContractError("CANDIDATE_EVIDENCE_BOX_SET_MISMATCH")
    boxes = tuple(
        _box_fact(box_id, pbo_by_id[box_id], allocation)
        for box_id, allocation in sorted(allocations.items())
    )
    routes: list[RouteEngineeringFact] = []
    for box_id in sorted(allocations):
        attributes = pbo_by_id[box_id].attributes
        if base_routes_unavailable:
            routes.append(
                RouteEngineeringFact.create(
                    route_id=f"{package.project_id}:{box_id}:ROUTING_NOT_GENERATED",
                    box_candidate_id=box_id,
                    route_status="UNAVAILABLE",
                    carrier_length_m=None,
                    access_gap_length_m=None,
                    root_reachable=None,
                    reuse_length_m=None,
                    new_length_m=None,
                    source_refs=("PUBLIC_ROUTE_INPUT:NOT_GENERATED",),
                    rule_refs=("SHARED-ROUTE-EVIDENCE-001",),
                )
            )
            continue
        anchor = attributes.get("carrier_anchor_code")
        gap = attributes.get("carrier_gap_m")
        if not anchor or gap is None:
            raise StageContractError("CANDIDATE_EVIDENCE_ROUTE_MAPPING_INVALID")
        routes.append(
            RouteEngineeringFact.create(
                route_id=f"{package.project_id}:{box_id}:ACCESS_REVIEW_GAP",
                box_candidate_id=box_id,
                route_status="REVIEW_GAP",
                carrier_length_m=None,
                access_gap_length_m=float(gap),
                root_reachable=None,
                reuse_length_m=None,
                new_length_m=None,
                source_refs=(f"PUBLIC_CARRIER_ANCHOR:{anchor}",),
                rule_refs=("SHARED-ROUTE-EVIDENCE-001",),
            )
        )
    return boxes, tuple(routes), tuple(getattr(option, "candidate_objects", ()))


def _hca03_detailed_routes(
    detailed: object,
    box_ids: set[str],
) -> tuple[RouteEngineeringFact, ...]:
    alternatives = {
        str(item.alternative_id): item for item in detailed.corridor.alternatives
    }
    assignment_by_pbo = {
        str(item.pbo_candidate_id): item for item in detailed.scheme.assignments
    }
    if set(assignment_by_pbo) != box_ids:
        raise StageContractError("CANDIDATE_EVIDENCE_ROUTE_MAPPING_INVALID")
    routes: list[RouteEngineeringFact] = []
    for box_id, assignment in sorted(assignment_by_pbo.items()):
        alternative = alternatives.get(str(assignment.route_alternative_id))
        if alternative is None:
            raise StageContractError("CANDIDATE_EVIDENCE_ROUTE_MAPPING_INVALID")
        carrier = float(alternative.carrier_core_length_m)
        sources = tuple(
            sorted(
                {
                    *(f"PUBLIC_RESOURCE:{value}" for value in alternative.source_object_ids),
                    *(f"PUBLIC_RESOURCE:{value}" for value in alternative.support_ids),
                }
            )
        ) or ("PUBLIC_RESOURCE:EVIDENCED_CARRIER",)
        routes.append(
            RouteEngineeringFact.create(
                route_id=str(alternative.alternative_id),
                box_candidate_id=box_id,
                route_status="REVIEW_GAP",
                carrier_length_m=carrier,
                access_gap_length_m=float(alternative.access_gap.length_m),
                root_reachable=None,
                reuse_length_m=carrier,
                new_length_m=None,
                source_refs=sources,
                rule_refs=("SHARED-EXPLICIT-CARRIER-ROUTING-001@1.0.0",),
            )
        )
    return tuple(routes)


_STATUS_PRIORITY = {
    EngineeringFactStatus.PASS: 0,
    EngineeringFactStatus.NOT_APPLICABLE: 1,
    EngineeringFactStatus.UNVERIFIABLE: 2,
    EngineeringFactStatus.FAIL: 3,
    EngineeringFactStatus.ERROR: 4,
}


def _constraint_facts(
    components: Iterable[object],
    candidate_objects: Iterable[object],
) -> tuple[EngineeringConstraintFact, ...]:
    accumulated: dict[tuple[str, tuple[str, ...]], dict[str, object]] = {}

    def add(
        code: str,
        status: EngineeringFactStatus | str,
        hard: bool,
        rule_ref: str,
        object_refs: tuple[str, ...],
        basis: str,
    ) -> None:
        normalized = _enum(status, EngineeringFactStatus, "status")
        key = (str(code), tuple(sorted(object_refs)))
        current = accumulated.get(key)
        if current is None:
            accumulated[key] = {
                "status": normalized,
                "hard": hard,
                "rules": {rule_ref},
                "basis": basis,
            }
            return
        current["hard"] = bool(current["hard"]) or hard
        current["rules"].add(rule_ref)
        if _STATUS_PRIORITY[normalized] > _STATUS_PRIORITY[current["status"]]:
            current["status"] = normalized
            current["basis"] = basis

    status_map = {
        "INFO": EngineeringFactStatus.PASS,
        "WARNING": EngineeringFactStatus.FAIL,
        "UNVERIFIABLE": EngineeringFactStatus.UNVERIFIABLE,
        "ERROR": EngineeringFactStatus.ERROR,
    }
    for component in components:
        if component is None:
            continue
        for finding in getattr(component, "findings", ()):
            severity = str(getattr(getattr(finding, "severity", ""), "value", ""))
            add(
                str(finding.code),
                status_map[severity],
                bool(finding.blocking),
                str(finding.rule_ref),
                (() if finding.object_ref is None else (str(finding.object_ref),)),
                f"Stage finding reported {severity}; blocking={bool(finding.blocking)}.",
            )
    for item in candidate_objects:
        for constraint in getattr(item, "constraint_results", ()):
            status = str(getattr(getattr(constraint, "status", ""), "value", ""))
            add(
                str(constraint.rule_id),
                status,
                bool(constraint.hard_constraint),
                str(constraint.rule_id),
                (str(item.candidate_id),),
                f"Candidate constraint reported {status}.",
            )
    return tuple(
        EngineeringConstraintFact.create(
            code=code,
            status=values["status"],
            hard_constraint=bool(values["hard"]),
            rule_refs=tuple(sorted(values["rules"])),
            object_refs=object_refs,
            basis=str(values["basis"]),
        )
        for (code, object_refs), values in sorted(accumulated.items())
    )


def _safety_constraints(
    result: object,
    candidate_objects: Iterable[object],
) -> tuple[EngineeringConstraintFact, EngineeringConstraintFact]:
    objects = tuple(candidate_objects)
    mutation_counts: list[int] = []
    for item in getattr(result.native_result, "options", ()):
        if not hasattr(item, "final_review") or not hasattr(
            item.final_review, "metrics"
        ):
            continue
        mutation_counts.append(
            int(item.final_review.metrics.get("source_mutation_count", 0))
        )
    immutable = all(
        getattr(item, "input_version", result.public_digest) == result.public_digest
        for item in objects
    ) and not any(mutation_counts)
    source_fact = EngineeringConstraintFact.create(
        code="SOURCE_IMMUTABILITY",
        status="PASS" if immutable else "FAIL",
        hard_constraint=True,
        rule_refs=("SAFETY-SOURCE-IMMUTABILITY-001",),
        object_refs=("PUBLIC_PROJECTION",),
        basis=(
            "Candidate input versions match the frozen public digest and recorded mutation audits are clear."
            if immutable
            else "A candidate input version or recorded mutation audit violates source immutability."
        ),
    )
    planner_input = _planner_input(result.native_result)
    forbidden_roles = {"COMPLETE_DESIGN", "DESIGN_RESULT", "GOLD_REFERENCE"}
    roles = {str(value).strip().upper() for value in planner_input.public_source_roles}
    audit = next(
        (item for item in result.stage_summaries if item.stage == "INPUT_AUDIT"),
        None,
    )
    isolated = (
        audit is not None
        and str(getattr(audit.status, "value", audit.status)) == "COMPLETE"
        and not roles.intersection(forbidden_roles)
    )
    isolation_fact = EngineeringConstraintFact.create(
        code="HIDDEN_TRUTH_ISOLATION",
        status="PASS" if isolated else "FAIL",
        hard_constraint=True,
        rule_refs=("SAFETY-PUBLIC-INPUT-ISOLATION-001",),
        object_refs=("PUBLIC_PROJECTION",),
        basis=(
            "The completed input audit verified allowed public source roles."
            if isolated
            else "The public-input audit or source-role isolation check failed."
        ),
    )
    return source_fact, isolation_fact


def _missing_codes(
    components: Iterable[object],
    explicit: Iterable[str],
) -> tuple[str, ...]:
    codes = set(explicit)
    for component in components:
        if component is None:
            continue
        for finding in getattr(component, "findings", ()):
            severity = str(getattr(getattr(finding, "severity", ""), "value", ""))
            if severity == "UNVERIFIABLE":
                codes.add(str(finding.code))
    return tuple(sorted(codes))


def freeze_candidate_engineering_snapshot(
    result: object,
    package: FrozenCandidatePackage,
) -> CandidateEngineeringSnapshot:
    """Freeze public engineering evidence for a reviewed candidate package."""

    _verify_freeze_scope(result, package)
    native = result.native_result
    premise_demands = _demand_facts(package.project_id, native, package)
    fibre_summary: FibreEngineeringSummary | None = None

    if package.project_id == "EJA02-MRJ02":
        boxes, routes, components, evidence_objects = _eja02_facts(native, package)
        explicit_missing = (
            "COST_CATALOGUE_MISSING",
            "OPTICAL_BUDGET_RULE_MISSING",
            "PERMIT_INPUT_MISSING",
            "PRODUCT_CATALOGUE_MISSING",
        )
    elif package.project_id == "HCA02":
        option = _select_option(native.options, package.option_key)
        boxes, routes, evidence_objects = _hca_access_facts(
            option, package, base_routes_unavailable=False
        )
        components = (native.audit, native.demand, option)
        explicit_missing = (
            "BPE_PRODUCT_CATALOGUE_MISSING",
            "BPE_PORT_RULE_MISSING",
            "COST_CATALOGUE_MISSING",
            "OPTICAL_BUDGET_RULE_MISSING",
            "PERMIT_INPUT_MISSING",
            "SPARE_CAPACITY_RULE_MISSING",
        )
    elif package.project_id == "HCA03" and package.detail_level == "BASE":
        option = _select_option(native.options, package.option_key)
        boxes, routes, evidence_objects = _hca_access_facts(
            option, package, base_routes_unavailable=True
        )
        components = (native.audit, native.demand, option)
        explicit_missing = (
            "COST_CATALOGUE_MISSING",
            "OPTICAL_BUDGET_RULE_MISSING",
            "PERMIT_INPUT_MISSING",
            "ROUTING_NOT_GENERATED",
        )
    elif package.project_id == "HCA03" and package.detail_level == "DETAILED":
        detailed = _select_option(native.options, package.option_key)
        access_key = package.option_key.split(":", 1)[0]
        access = _select_option(native.base.options, access_key)
        boxes, _, evidence_objects = _hca_access_facts(
            access, package, base_routes_unavailable=True
        )
        routes = _hca03_detailed_routes(
            detailed, {item.box_candidate_id for item in boxes}
        )
        components = (
            native.base.audit,
            native.base.demand,
            access,
            detailed.corridor,
            detailed.scheme,
            detailed.capacity,
            detailed.fibre_draft,
            detailed.final_review,
        )
        fibre_summary = FibreEngineeringSummary.create(
            required_service_units=sum(
                int(item.required_service_units)
                for item in detailed.capacity.requirements
            ),
            capacity_requirement_count=len(detailed.capacity.requirements),
            selected_capacity_count=sum(
                item.selected_capacity is not None
                for item in detailed.capacity.requirements
            ),
            demand_slot_count=len(detailed.fibre_draft.demand_slots),
            allocated_fibre_count=len(detailed.fibre_draft.fibres),
            reserved_fibre_count=int(
                detailed.fibre_draft.metrics.get("reserved_fibre_count", 0)
            ),
            upstream_occupancy_resolved=not bool(
                detailed.final_review.metrics.get("unresolved_upstream", True)
            ),
            product_structure_confirmed=bool(
                detailed.capacity.report.metrics.get("formal_product_confirmed", False)
            ),
            rule_refs=("SHARED-HCA03-FIBRE-DRAFT-001@1.0.0",),
        )
        explicit_missing = (
            "CABLE_CATALOGUE_MISSING",
            "COST_CATALOGUE_MISSING",
            "OPTICAL_BUDGET_RULE_MISSING",
            "PERMIT_INPUT_MISSING",
            "PORT_RULE_MISSING",
            "SPLITTER_RULE_MISSING",
            "UPSTREAM_FIBRE_UNRESOLVED",
        )
    else:
        raise StageContractError("CANDIDATE_EVIDENCE_ADAPTER_UNSUPPORTED")

    constraints = (
        *_constraint_facts(components, evidence_objects),
        *_safety_constraints(result, evidence_objects),
    )
    return CandidateEngineeringSnapshot.create(
        adapter_id=package.adapter_id,
        project_id=package.project_id,
        scenario_id=package.scenario_id,
        public_digest=package.public_digest,
        option_key=package.option_key,
        detail_level=package.detail_level,
        assignment_scope=package.assignment_scope,
        candidate_package_digest=package.package_digest,
        premise_demands=premise_demands,
        boxes=boxes,
        routes=routes,
        constraints=constraints,
        fibre_summary=fibre_summary,
        missing_input_codes=_missing_codes(components, explicit_missing),
    )


__all__ = [
    "BoxEngineeringFact",
    "CandidateDeploymentRole",
    "CandidateEngineeringSnapshot",
    "CapacityEvidenceStatus",
    "EngineeringConstraintFact",
    "EngineeringFactStatus",
    "FibreEngineeringSummary",
    "PremiseDemandFact",
    "RouteEngineeringFact",
    "RouteEvidenceStatus",
    "freeze_candidate_engineering_snapshot",
]
