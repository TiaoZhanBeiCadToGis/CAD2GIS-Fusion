"""Deterministic engineering-gap contracts for post-conversion design.

Gap records diagnose a frozen eight-layer delivery.  They never mutate source
facts and never assert that a review item is an engineering error.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from types import MappingProxyType
from typing import Any

from .models import SpatialStatus


GAP_SCHEMA_VERSION = "1.1"
BUSINESS_LAYERS = frozenset(
    {"SITE", "BOITE", "PTECH", "IMB", "CABLE", "INFRASTRUCTURE", "ZPM", "ZNRO"}
)


class GapKind(str, Enum):
    SUSPECT_CABLE = "SUSPECT_CABLE"
    UNCONNECTED_PREMISE = "UNCONNECTED_PREMISE"
    UNRESOLVED_SERVICE_RELATION = "UNRESOLVED_SERVICE_RELATION"
    INPUT_EVIDENCE_GAP = "INPUT_EVIDENCE_GAP"


class GapSeverity(str, Enum):
    INFO = "INFO"
    WARNING = "WARNING"
    REVIEW = "REVIEW"
    BLOCKING = "BLOCKING"


class GapDecisionStatus(str, Enum):
    PENDING = "PENDING"
    CONFIRMED_VALID = "CONFIRMED_VALID"
    EXCLUDED = "EXCLUDED"
    NEEDS_INFORMATION = "NEEDS_INFORMATION"


def _text(value: object, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value.strip()


def _enum(value: Enum | str, kind: type[Enum], name: str):
    if isinstance(value, kind):
        return value
    try:
        return kind(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} has an unsupported value: {value!r}") from exc


def _strings(
    values: object,
    name: str,
    *,
    allow_empty: bool = False,
    sort: bool = False,
) -> tuple[str, ...]:
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise TypeError(f"{name} must be a sequence of non-empty strings")
    normalized = tuple(_text(item, name) for item in values)
    if not allow_empty and not normalized:
        raise ValueError(f"{name} must contain at least one value")
    if len(set(normalized)) != len(normalized):
        raise ValueError(f"{name} must not contain duplicate values")
    return tuple(sorted(normalized)) if sort else normalized


def _thaw_json(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _thaw_json(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_thaw_json(item) for item in value]
    if isinstance(value, list):
        return [_thaw_json(item) for item in value]
    return value


def _freeze_json(value: Any, name: str) -> Any:
    try:
        encoded = json.dumps(
            _thaw_json(value),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        copied = json.loads(encoded)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must contain JSON-safe finite values") from exc

    def freeze(item: Any) -> Any:
        if isinstance(item, dict):
            return MappingProxyType({str(key): freeze(child) for key, child in item.items()})
        if isinstance(item, list):
            return tuple(freeze(child) for child in item)
        return item

    return freeze(copied)


def _canonical_json(value: Mapping[str, Any]) -> bytes:
    return json.dumps(
        _thaw_json(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _sha256_hex(value: str, name: str, *, allow_empty: bool = False) -> str:
    if allow_empty and value == "":
        return ""
    normalized = _text(value, name).upper()
    if len(normalized) != 64 or any(character not in "0123456789ABCDEF" for character in normalized):
        raise ValueError(f"{name} must be a 64-character SHA-256 hex digest")
    return normalized


def stable_gap_id(
    input_version: str,
    kind: GapKind | str,
    rule_id: str,
    object_ids: Sequence[str],
) -> str:
    """Create an order-independent, version-pinned internal gap identity."""

    normalized_kind = _enum(kind, GapKind, "kind")
    normalized_ids = _strings(object_ids, "object_ids", sort=True)
    payload = "|".join(
        (_text(input_version, "input_version"), normalized_kind.value,
         _text(rule_id, "rule_id"), *normalized_ids)
    )
    return "GAP-" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:20].upper()


@dataclass(frozen=True)
class EngineeringGap:
    gap_id: str
    kind: GapKind
    severity: GapSeverity
    layer: str | None
    object_ids: tuple[str, ...]
    rule_id: str
    summary: str
    evidence: tuple[Mapping[str, Any], ...]
    allowed_actions: tuple[str, ...]
    blocking_inputs: tuple[str, ...] = ()
    metrics: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        gap_id = _text(self.gap_id, "gap_id")
        if not gap_id.startswith("GAP-") or len(gap_id) != 24:
            raise ValueError("gap_id must use the stable GAP- identity format")
        object.__setattr__(self, "gap_id", gap_id)
        object.__setattr__(self, "kind", _enum(self.kind, GapKind, "kind"))
        object.__setattr__(self, "severity", _enum(self.severity, GapSeverity, "severity"))
        if self.layer is not None:
            layer = _text(self.layer, "layer").upper()
            if layer not in BUSINESS_LAYERS:
                raise ValueError(f"layer has an unsupported value: {self.layer!r}")
            object.__setattr__(self, "layer", layer)
        object.__setattr__(self, "object_ids", _strings(self.object_ids, "object_ids", sort=True))
        object.__setattr__(self, "rule_id", _text(self.rule_id, "rule_id"))
        object.__setattr__(self, "summary", _text(self.summary, "summary"))
        if isinstance(self.evidence, (str, bytes)) or not isinstance(self.evidence, Sequence):
            raise TypeError("evidence must be a sequence of JSON objects")
        frozen_evidence = tuple(_freeze_json(item, "evidence") for item in self.evidence)
        if not frozen_evidence or not all(isinstance(item, Mapping) for item in frozen_evidence):
            raise ValueError("evidence must contain at least one JSON object")
        object.__setattr__(self, "evidence", frozen_evidence)
        object.__setattr__(
            self, "allowed_actions", _strings(self.allowed_actions, "allowed_actions")
        )
        object.__setattr__(
            self,
            "blocking_inputs",
            _strings(self.blocking_inputs, "blocking_inputs", allow_empty=True, sort=True),
        )
        metrics = _freeze_json(self.metrics, "metrics")
        if not isinstance(metrics, Mapping):
            raise TypeError("metrics must be a JSON object")
        object.__setattr__(self, "metrics", metrics)

    @classmethod
    def create(
        cls,
        *,
        input_version: str,
        kind: GapKind | str,
        severity: GapSeverity | str,
        layer: str | None,
        object_ids: Sequence[str],
        rule_id: str,
        summary: str,
        evidence: Sequence[Mapping[str, Any]],
        allowed_actions: Sequence[str],
        blocking_inputs: Sequence[str] = (),
        metrics: Mapping[str, Any] | None = None,
    ) -> "EngineeringGap":
        return cls(
            gap_id=stable_gap_id(input_version, kind, rule_id, object_ids),
            kind=kind,
            severity=severity,
            layer=layer,
            object_ids=tuple(object_ids),
            rule_id=rule_id,
            summary=summary,
            evidence=tuple(evidence),
            allowed_actions=tuple(allowed_actions),
            blocking_inputs=tuple(blocking_inputs),
            metrics={} if metrics is None else metrics,
        )

    def to_record(self) -> dict[str, Any]:
        return {
            "gap_id": self.gap_id,
            "kind": self.kind.value,
            "severity": self.severity.value,
            "layer": self.layer,
            "object_ids": list(self.object_ids),
            "rule_id": self.rule_id,
            "summary": self.summary,
            "evidence": _thaw_json(self.evidence),
            "allowed_actions": list(self.allowed_actions),
            "blocking_inputs": list(self.blocking_inputs),
            "metrics": _thaw_json(self.metrics),
        }

    @classmethod
    def from_record(cls, record: Mapping[str, Any]) -> "EngineeringGap":
        if not isinstance(record, Mapping):
            raise TypeError("EngineeringGap record must be a mapping")
        return cls(
            gap_id=record["gap_id"],
            kind=record["kind"],
            severity=record["severity"],
            layer=record.get("layer"),
            object_ids=tuple(record["object_ids"]),
            rule_id=record["rule_id"],
            summary=record["summary"],
            evidence=tuple(record["evidence"]),
            allowed_actions=tuple(record["allowed_actions"]),
            blocking_inputs=tuple(record.get("blocking_inputs", [])),
            metrics=record.get("metrics", {}),
        )


@dataclass(frozen=True)
class GapInventory:
    input_version: str
    rule_version: str
    profile: str
    spatial_status: SpatialStatus
    gaps: tuple[EngineeringGap, ...]
    source_gpkg_sha256: str = ""
    profile_digest: str = ""
    schema_version: str = GAP_SCHEMA_VERSION
    business_digest: str = ""
    counts: Mapping[str, int] = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "input_version", _text(self.input_version, "input_version"))
        object.__setattr__(self, "rule_version", _text(self.rule_version, "rule_version"))
        object.__setattr__(self, "profile", _text(self.profile, "profile"))
        object.__setattr__(
            self, "spatial_status", _enum(self.spatial_status, SpatialStatus, "spatial_status")
        )
        object.__setattr__(self, "schema_version", _text(self.schema_version, "schema_version"))
        if self.schema_version != GAP_SCHEMA_VERSION:
            raise ValueError(f"Unsupported gap schema version: {self.schema_version}")
        if not isinstance(self.gaps, (list, tuple)) or not all(
            isinstance(item, EngineeringGap) for item in self.gaps
        ):
            raise TypeError("gaps must contain EngineeringGap values")
        ordered = tuple(sorted(self.gaps, key=lambda item: (item.kind.value, item.gap_id)))
        gap_ids = [item.gap_id for item in ordered]
        if len(gap_ids) != len(set(gap_ids)):
            raise ValueError("gaps must not contain duplicate gap_id values")
        for gap in ordered:
            expected_gap_id = stable_gap_id(
                self.input_version, gap.kind, gap.rule_id, gap.object_ids
            )
            if gap.gap_id != expected_gap_id:
                raise ValueError(
                    f"gap_id is not pinned to the inventory version: {gap.gap_id}"
                )
        object.__setattr__(self, "gaps", ordered)
        digest = _sha256_hex(
            self.source_gpkg_sha256, "source_gpkg_sha256", allow_empty=True
        )
        object.__setattr__(self, "source_gpkg_sha256", digest)
        profile_digest = _sha256_hex(
            self.profile_digest, "profile_digest", allow_empty=True
        )
        object.__setattr__(self, "profile_digest", profile_digest)
        counts = MappingProxyType(dict(sorted(Counter(item.kind.value for item in ordered).items())))
        object.__setattr__(self, "counts", counts)

        calculated = hashlib.sha256(_canonical_json(self._business_record())).hexdigest().upper()
        if self.business_digest:
            supplied = _sha256_hex(self.business_digest, "business_digest")
            if supplied != calculated:
                raise ValueError("gap inventory business digest does not match its records")
        object.__setattr__(self, "business_digest", calculated)

    @classmethod
    def create(
        cls,
        input_version: str,
        rule_version: str,
        profile: str,
        spatial_status: SpatialStatus | str,
        gaps: Sequence[EngineeringGap],
        *,
        source_gpkg_sha256: str = "",
        profile_digest: str = "",
    ) -> "GapInventory":
        return cls(
            input_version=input_version,
            rule_version=rule_version,
            profile=profile,
            spatial_status=spatial_status,
            gaps=tuple(gaps),
            source_gpkg_sha256=source_gpkg_sha256,
            profile_digest=profile_digest,
        )

    def _business_record(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "input_version": self.input_version,
            "rule_version": self.rule_version,
            "profile": self.profile,
            "spatial_status": self.spatial_status.value,
            "source_gpkg_sha256": self.source_gpkg_sha256,
            "profile_digest": self.profile_digest,
            "counts": dict(self.counts),
            "gaps": [item.to_record() for item in self.gaps],
        }

    def to_record(self) -> dict[str, Any]:
        return {**self._business_record(), "business_digest": self.business_digest}

    @classmethod
    def from_record(cls, record: Mapping[str, Any]) -> "GapInventory":
        if not isinstance(record, Mapping):
            raise TypeError("GapInventory record must be a mapping")
        inventory = cls(
            input_version=record["input_version"],
            rule_version=record["rule_version"],
            profile=record["profile"],
            spatial_status=record["spatial_status"],
            gaps=tuple(EngineeringGap.from_record(item) for item in record.get("gaps", [])),
            source_gpkg_sha256=record.get("source_gpkg_sha256", ""),
            profile_digest=record.get("profile_digest", ""),
            schema_version=record.get("schema_version", GAP_SCHEMA_VERSION),
            business_digest=record.get("business_digest", ""),
        )
        supplied_counts = record.get("counts", {})
        if dict(inventory.counts) != supplied_counts:
            raise ValueError("gap inventory counts do not match its records")
        return inventory

    def select(
        self,
        gap_ids: Sequence[str],
        *,
        kind: GapKind | str | None = None,
    ) -> tuple[EngineeringGap, ...]:
        normalized = _strings(gap_ids, "gap_ids", allow_empty=True)
        expected_kind = None if kind is None else _enum(kind, GapKind, "kind")
        index = {item.gap_id: item for item in self.gaps}
        unknown = [item for item in normalized if item not in index]
        if unknown:
            raise ValueError(f"Unknown gap_id values: {unknown}")
        selected = tuple(index[item] for item in normalized)
        wrong = [item.gap_id for item in selected if expected_kind and item.kind is not expected_kind]
        if wrong:
            raise ValueError(f"Selected gaps do not match requested kind {expected_kind.value}: {wrong}")
        return tuple(sorted(selected, key=lambda item: item.gap_id))


@dataclass(frozen=True)
class GapDecision:
    decision_id: str
    input_version: str
    rule_version: str
    gap_id: str
    status: GapDecisionStatus
    actor: str
    reason: str
    sequence: int
    decided_at: datetime
    missing_information: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "decision_id", _text(self.decision_id, "decision_id"))
        object.__setattr__(self, "input_version", _text(self.input_version, "input_version"))
        object.__setattr__(self, "rule_version", _text(self.rule_version, "rule_version"))
        object.__setattr__(self, "gap_id", _text(self.gap_id, "gap_id"))
        status = _enum(self.status, GapDecisionStatus, "status")
        if status is GapDecisionStatus.PENDING:
            raise ValueError("PENDING is represented by the absence of a gap decision")
        object.__setattr__(self, "status", status)
        object.__setattr__(self, "actor", _text(self.actor, "actor"))
        object.__setattr__(self, "reason", _text(self.reason, "reason"))
        if isinstance(self.sequence, bool) or not isinstance(self.sequence, int) or self.sequence < 1:
            raise ValueError("sequence must be a positive integer")
        if not isinstance(self.decided_at, datetime) or self.decided_at.tzinfo is None:
            raise ValueError("decided_at must be a timezone-aware datetime")
        missing = _strings(
            self.missing_information,
            "missing_information",
            allow_empty=True,
            sort=True,
        )
        if status is GapDecisionStatus.NEEDS_INFORMATION and not missing:
            raise ValueError("NEEDS_INFORMATION requires missing_information")
        if status is not GapDecisionStatus.NEEDS_INFORMATION and missing:
            raise ValueError("missing_information is only valid for NEEDS_INFORMATION")
        object.__setattr__(self, "missing_information", missing)
        identity_record = {
            "input_version": self.input_version,
            "rule_version": self.rule_version,
            "gap_id": self.gap_id,
            "status": self.status.value,
            "actor": self.actor,
            "reason": self.reason,
            "sequence": self.sequence,
            "decided_at": self.decided_at.isoformat(),
            "missing_information": list(self.missing_information),
        }
        expected_id = "GDEC-" + hashlib.sha256(
            _canonical_json(identity_record)
        ).hexdigest()[:20].upper()
        if self.decision_id != expected_id:
            raise ValueError("decision_id does not match the decision record")

    @classmethod
    def create(
        cls,
        inventory: GapInventory,
        gap: EngineeringGap,
        status: GapDecisionStatus | str,
        actor: str,
        reason: str,
        missing_information: Sequence[str] = (),
        *,
        sequence: int,
        decided_at: datetime | None = None,
    ) -> "GapDecision":
        if gap.gap_id not in {item.gap_id for item in inventory.gaps}:
            raise ValueError("gap does not belong to the supplied inventory")
        when = decided_at or datetime.now(timezone.utc)
        normalized_status = _enum(status, GapDecisionStatus, "status")
        identity_record = {
            "input_version": inventory.input_version,
            "rule_version": inventory.rule_version,
            "gap_id": gap.gap_id,
            "status": normalized_status.value,
            "actor": _text(actor, "actor"),
            "reason": _text(reason, "reason"),
            "sequence": sequence,
            "decided_at": when.isoformat(),
            "missing_information": sorted(missing_information),
        }
        decision_id = "GDEC-" + hashlib.sha256(_canonical_json(identity_record)).hexdigest()[:20].upper()
        return cls(
            decision_id=decision_id,
            input_version=inventory.input_version,
            rule_version=inventory.rule_version,
            gap_id=gap.gap_id,
            status=normalized_status,
            actor=actor,
            reason=reason,
            sequence=sequence,
            decided_at=when,
            missing_information=tuple(missing_information),
        )

    def to_record(self) -> dict[str, Any]:
        return {
            "decision_id": self.decision_id,
            "input_version": self.input_version,
            "rule_version": self.rule_version,
            "gap_id": self.gap_id,
            "status": self.status.value,
            "actor": self.actor,
            "reason": self.reason,
            "sequence": self.sequence,
            "decided_at": self.decided_at.isoformat(),
            "missing_information": list(self.missing_information),
        }

    @classmethod
    def from_record(cls, record: Mapping[str, Any]) -> "GapDecision":
        if not isinstance(record, Mapping):
            raise TypeError("GapDecision record must be a mapping")
        try:
            decided_at = datetime.fromisoformat(record["decided_at"])
        except (TypeError, ValueError) as exc:
            raise ValueError("decided_at must be an ISO 8601 datetime") from exc
        return cls(
            decision_id=record["decision_id"],
            input_version=record["input_version"],
            rule_version=record["rule_version"],
            gap_id=record["gap_id"],
            status=record["status"],
            actor=record["actor"],
            reason=record["reason"],
            sequence=record["sequence"],
            decided_at=decided_at,
            missing_information=tuple(record.get("missing_information", [])),
        )


def normalize_gap_decisions(
    inventory: GapInventory,
    values: Mapping[str, GapDecision | Mapping[str, Any]] | None,
) -> dict[str, GapDecision]:
    """Validate latest decisions as complete, inventory-pinned audit records."""

    if not isinstance(inventory, GapInventory):
        raise TypeError("inventory must be a GapInventory")
    if values is None:
        return {}
    if not isinstance(values, Mapping):
        raise TypeError("gap_decisions must be a mapping")
    gaps = {gap.gap_id: gap for gap in inventory.gaps}
    result: dict[str, GapDecision] = {}
    for raw_gap_id, raw_decision in values.items():
        if not isinstance(raw_gap_id, str) or raw_gap_id not in gaps:
            raise ValueError(f"decision references an unknown gap: {raw_gap_id!r}")
        if isinstance(raw_decision, GapDecision):
            decision = GapDecision.from_record(raw_decision.to_record())
        elif isinstance(raw_decision, Mapping):
            decision = GapDecision.from_record(raw_decision)
        else:
            raise TypeError("gap decision values must be complete GapDecision records")
        if (
            decision.gap_id != raw_gap_id
            or decision.input_version != inventory.input_version
            or decision.rule_version != inventory.rule_version
        ):
            raise ValueError("gap decision is not pinned to this inventory")
        if decision.status.value not in gaps[raw_gap_id].allowed_actions:
            raise ValueError("gap decision action is not allowed for its gap")
        result[raw_gap_id] = decision
    decision_ids = [item.decision_id for item in result.values()]
    sequences = [item.sequence for item in result.values()]
    if len(decision_ids) != len(set(decision_ids)):
        raise ValueError("gap decision IDs must be unique")
    if len(sequences) != len(set(sequences)):
        raise ValueError("gap decision sequences must be unique")
    return dict(sorted(result.items()))


def gap_decision_context(
    decisions: Mapping[str, GapDecision],
) -> tuple[list[dict[str, Any]], str, int]:
    """Return canonical latest records, their digest, and journal revision."""

    if not isinstance(decisions, Mapping) or not all(
        isinstance(key, str) and isinstance(value, GapDecision)
        for key, value in decisions.items()
    ):
        raise TypeError("decisions must map gap IDs to GapDecision values")
    records = [decisions[key].to_record() for key in sorted(decisions)]
    digest = hashlib.sha256(
        json.dumps(
            records,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    ).hexdigest().upper()
    revision = max((item.sequence for item in decisions.values()), default=0)
    return records, digest, revision


def write_gap_inventory(inventory: GapInventory, path: str | Path) -> Path:
    if not isinstance(inventory, GapInventory):
        raise TypeError("inventory must be a GapInventory")
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(
        inventory.to_record(),
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
        allow_nan=False,
    ) + "\n"
    temporary_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            newline="\n",
            dir=destination.parent,
            prefix=f".{destination.name}.",
            suffix=".tmp",
            delete=False,
        ) as temporary:
            temporary.write(payload)
            temporary_name = temporary.name
        os.replace(temporary_name, destination)
    finally:
        if temporary_name and Path(temporary_name).exists():
            Path(temporary_name).unlink()
    return destination


def load_gap_inventory(path: str | Path) -> GapInventory:
    source = Path(path)
    try:
        record = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Cannot read gap inventory: {source}") from exc
    return GapInventory.from_record(record)


__all__ = [
    "BUSINESS_LAYERS",
    "GAP_SCHEMA_VERSION",
    "EngineeringGap",
    "GapDecision",
    "GapDecisionStatus",
    "GapInventory",
    "GapKind",
    "GapSeverity",
    "gap_decision_context",
    "load_gap_inventory",
    "normalize_gap_decisions",
    "stable_gap_id",
    "write_gap_inventory",
]
