"""Immutable contracts for evidence-bound AI-assisted design."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import Enum
from hashlib import sha256
import json
from types import MappingProxyType
from typing import Any


class TaskKind(str, Enum):
    PREMISE_CONNECTION = "PREMISE_CONNECTION"
    CABLE_REPAIR = "CABLE_REPAIR"
    ROUTE_OPTIMIZATION = "ROUTE_OPTIMIZATION"


class RoutePolicy(str, Enum):
    REUSE_FIRST = "REUSE_FIRST"
    SHORTEST_VALID = "SHORTEST_VALID"
    MIN_NEW_BUILD = "MIN_NEW_BUILD"
    BALANCED = "BALANCED"


def thaw_json(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): thaw_json(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [thaw_json(item) for item in value]
    return value


def freeze_json(value: Any, name: str) -> Any:
    try:
        copied = json.loads(json.dumps(
            thaw_json(value), ensure_ascii=False, sort_keys=True,
            separators=(",", ":"), allow_nan=False,
        ))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must contain finite JSON values") from exc

    def freeze(item: Any) -> Any:
        if isinstance(item, dict):
            return MappingProxyType({str(key): freeze(child) for key, child in item.items()})
        if isinstance(item, list):
            return tuple(freeze(child) for child in item)
        return item

    return freeze(copied)


def canonical_digest(value: Any) -> str:
    payload = json.dumps(
        thaw_json(value), ensure_ascii=False, sort_keys=True,
        separators=(",", ":"), allow_nan=False,
    ).encode("utf-8")
    return sha256(payload).hexdigest()


def _text(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} is required")
    return value.strip()


def _strings(values: Sequence[str], name: str, *, empty: bool = False) -> tuple[str, ...]:
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise TypeError(f"{name} must be a sequence")
    result = tuple(_text(value, name) for value in values)
    if not empty and not result:
        raise ValueError(f"{name} must not be empty")
    if len(set(result)) != len(result):
        raise ValueError(f"{name} contains duplicate values")
    return result


def _sha(value: str, name: str) -> str:
    digest = _text(value, name).upper()
    if len(digest) != 64 or any(character not in "0123456789ABCDEF" for character in digest):
        raise ValueError(f"{name} must be a SHA-256 digest")
    return digest


@dataclass(frozen=True, slots=True)
class EvidencePacket:
    packet_id: str
    input_version: str
    input_sha256: str
    profile: str
    crs_status: str
    selected_gap_ids: tuple[str, ...]
    fact_objects: tuple[Mapping[str, Any], ...]
    network_paths: tuple[Mapping[str, Any], ...]
    review_findings: tuple[Mapping[str, Any], ...]
    user_decisions: tuple[Mapping[str, Any], ...]
    standard_chunks: tuple[Mapping[str, Any], ...]
    unavailable_evidence: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "input_version", _text(self.input_version, "input_version"))
        object.__setattr__(self, "input_sha256", _sha(self.input_sha256, "input_sha256"))
        object.__setattr__(self, "profile", _text(self.profile, "profile"))
        object.__setattr__(self, "crs_status", _text(self.crs_status, "crs_status"))
        object.__setattr__(self, "selected_gap_ids", _strings(self.selected_gap_ids, "selected_gap_ids"))
        for name in (
            "fact_objects", "network_paths", "review_findings", "user_decisions",
            "standard_chunks",
        ):
            values = tuple(freeze_json(item, name) for item in getattr(self, name))
            if not all(isinstance(item, Mapping) for item in values):
                raise TypeError(f"{name} must contain objects")
            object.__setattr__(self, name, values)
        object.__setattr__(
            self, "unavailable_evidence",
            tuple(sorted(set(_strings(self.unavailable_evidence, "unavailable_evidence", empty=True)))),
        )
        expected = "EPK-" + canonical_digest(self._identity_record())[:20].upper()
        if self.packet_id != expected:
            raise ValueError("packet_id does not match packet evidence")

    @classmethod
    def create(
        cls,
        *,
        input_version: str,
        input_sha256: str,
        profile: str,
        crs_status: str,
        selected_gap_ids: Sequence[str],
        fact_objects: Sequence[Mapping[str, Any]],
        network_paths: Sequence[Mapping[str, Any]] = (),
        review_findings: Sequence[Mapping[str, Any]] = (),
        user_decisions: Sequence[Mapping[str, Any]] = (),
        standard_chunks: Sequence[Mapping[str, Any]] = (),
        unavailable_evidence: Sequence[str] = (),
    ) -> "EvidencePacket":
        record = {
            "input_version": input_version,
            "input_sha256": input_sha256.upper(),
            "profile": profile,
            "crs_status": crs_status,
            "selected_gap_ids": list(selected_gap_ids),
            "fact_objects": list(fact_objects),
            "network_paths": list(network_paths),
            "review_findings": list(review_findings),
            "user_decisions": list(user_decisions),
            "standard_chunks": list(standard_chunks),
            "unavailable_evidence": sorted(set(unavailable_evidence)),
        }
        return cls(packet_id="EPK-" + canonical_digest(record)[:20].upper(), **{
            **record,
            "selected_gap_ids": tuple(record["selected_gap_ids"]),
            "fact_objects": tuple(record["fact_objects"]),
            "network_paths": tuple(record["network_paths"]),
            "review_findings": tuple(record["review_findings"]),
            "user_decisions": tuple(record["user_decisions"]),
            "standard_chunks": tuple(record["standard_chunks"]),
            "unavailable_evidence": tuple(record["unavailable_evidence"]),
        })

    def _identity_record(self) -> dict[str, Any]:
        return {key: value for key, value in self.to_record().items() if key != "packet_id"}

    @property
    def fact_refs(self) -> tuple[str, ...]:
        return tuple(str(item["object_ref"]) for item in self.fact_objects)

    @property
    def standard_chunk_ids(self) -> tuple[str, ...]:
        return tuple(str(item["chunk_id"]) for item in self.standard_chunks)

    def to_record(self) -> dict[str, Any]:
        return {
            "packet_id": self.packet_id,
            "input_version": self.input_version,
            "input_sha256": self.input_sha256,
            "profile": self.profile,
            "crs_status": self.crs_status,
            "selected_gap_ids": list(self.selected_gap_ids),
            "fact_objects": thaw_json(self.fact_objects),
            "network_paths": thaw_json(self.network_paths),
            "review_findings": thaw_json(self.review_findings),
            "user_decisions": thaw_json(self.user_decisions),
            "standard_chunks": thaw_json(self.standard_chunks),
            "unavailable_evidence": list(self.unavailable_evidence),
        }


@dataclass(frozen=True, slots=True)
class DesignIntent:
    intent_id: str
    task_kind: TaskKind
    target_refs: tuple[str, ...]
    anchor_refs: tuple[str, ...]
    via_refs: tuple[str, ...]
    route_policy: RoutePolicy
    proposed_actions: tuple[Mapping[str, Any], ...]
    assumptions: tuple[str, ...]
    blocking_inputs: tuple[str, ...]
    standard_refs: tuple[str, ...]
    evidence_refs: tuple[str, ...]
    rationale: str
    expected_benefits: tuple[str, ...]
    risks: tuple[str, ...]
    alternative_rank: int

    @classmethod
    def from_model_record(cls, record: Mapping[str, Any]) -> "DesignIntent":
        values = dict(record)
        values["task_kind"] = TaskKind(values["task_kind"])
        values["route_policy"] = RoutePolicy(values["route_policy"])
        for name in (
            "target_refs", "anchor_refs", "via_refs", "assumptions", "blocking_inputs",
            "standard_refs", "evidence_refs", "expected_benefits", "risks",
        ):
            values[name] = _strings(values[name], name, empty=name in {"via_refs", "assumptions", "blocking_inputs", "risks", "standard_refs"})
        actions = tuple(freeze_json(item, "proposed_actions") for item in values["proposed_actions"])
        if not actions or not all(isinstance(item, Mapping) for item in actions):
            raise ValueError("proposed_actions must contain objects")
        values["proposed_actions"] = actions
        values["rationale"] = _text(values["rationale"], "rationale")
        rank = values["alternative_rank"]
        if isinstance(rank, bool) or not isinstance(rank, int) or not 1 <= rank <= 3:
            raise ValueError("alternative_rank must be between 1 and 3")
        identity = {key: thaw_json(value) for key, value in values.items()}
        return cls(intent_id="INT-" + canonical_digest(identity)[:20].upper(), **values)

    def to_record(self) -> dict[str, Any]:
        return {
            "intent_id": self.intent_id,
            "task_kind": self.task_kind.value,
            "target_refs": list(self.target_refs),
            "anchor_refs": list(self.anchor_refs),
            "via_refs": list(self.via_refs),
            "route_policy": self.route_policy.value,
            "proposed_actions": thaw_json(self.proposed_actions),
            "assumptions": list(self.assumptions),
            "blocking_inputs": list(self.blocking_inputs),
            "standard_refs": list(self.standard_refs),
            "evidence_refs": list(self.evidence_refs),
            "rationale": self.rationale,
            "expected_benefits": list(self.expected_benefits),
            "risks": list(self.risks),
            "alternative_rank": self.alternative_rank,
        }


@dataclass(frozen=True, slots=True)
class AiPlanningRun:
    run_id: str
    status: str
    actual_model_inference: bool
    model: str
    model_digest: str
    knowledge_index_digest: str
    intents: tuple[DesignIntent, ...] = ()
    constraint_rounds: tuple[Mapping[str, Any], ...] = ()
    scenario_ids: tuple[str, ...] = ()
    revision_count: int = 0
    packet_id: str = ""
    prompt_version: str = ""
    response_digests: tuple[str, ...] = ()
    guardrail_errors: tuple[str, ...] = ()
    telemetry: tuple[Mapping[str, Any], ...] = ()
    rejected_alternatives: tuple[Mapping[str, Any], ...] = ()

    def __post_init__(self) -> None:
        for name in ("status", "model", "model_digest", "knowledge_index_digest", "packet_id", "prompt_version"):
            object.__setattr__(self, name, _text(getattr(self, name), name))
        if self.status not in {"PLANNED", "BLOCKED", "FAILED", "COMPLETED"}:
            raise ValueError("unsupported AI planning status")
        if not isinstance(self.actual_model_inference, bool):
            raise TypeError("actual_model_inference must be a boolean")
        if not all(isinstance(item, DesignIntent) for item in self.intents):
            raise TypeError("intents must contain DesignIntent values")
        if len(self.intents) > 3:
            raise ValueError("AI may return at most three alternatives")
        if isinstance(self.revision_count, bool) or not 0 <= self.revision_count <= 2:
            raise ValueError("revision_count must be between zero and two")
        object.__setattr__(self, "constraint_rounds", tuple(freeze_json(item, "constraint_rounds") for item in self.constraint_rounds))
        object.__setattr__(self, "telemetry", tuple(freeze_json(item, "telemetry") for item in self.telemetry))
        object.__setattr__(self, "rejected_alternatives", tuple(
            freeze_json(item, "rejected_alternatives") for item in self.rejected_alternatives
        ))
        object.__setattr__(self, "scenario_ids", _strings(self.scenario_ids, "scenario_ids", empty=True))
        object.__setattr__(self, "response_digests", tuple(
            _text(item, "response_digests") for item in self.response_digests
        ))
        object.__setattr__(self, "guardrail_errors", tuple(str(item) for item in self.guardrail_errors))
        expected = self.stable_run_id(
            packet_id=self.packet_id,
            model_digest=self.model_digest,
            knowledge_index_digest=self.knowledge_index_digest,
            prompt_version=self.prompt_version,
        )
        if self.run_id != expected:
            raise ValueError("run_id does not match the stable planning identity")

    @staticmethod
    def stable_run_id(
        *, packet_id: str, model_digest: str, knowledge_index_digest: str,
        prompt_version: str,
    ) -> str:
        identity = {
            "packet_id": packet_id,
            "model_digest": model_digest,
            "knowledge_index_digest": knowledge_index_digest,
            "prompt_version": prompt_version,
        }
        return "AIR-" + canonical_digest(identity)[:20].upper()

    @classmethod
    def create(cls, **values: Any) -> "AiPlanningRun":
        identity = {
            key: values[key] for key in (
                "packet_id", "model_digest", "knowledge_index_digest", "prompt_version"
            )
        }
        return cls(run_id=cls.stable_run_id(**identity), **values)

    def to_record(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "status": self.status,
            "actual_model_inference": self.actual_model_inference,
            "model": self.model,
            "model_digest": self.model_digest,
            "knowledge_index_digest": self.knowledge_index_digest,
            "intents": [item.to_record() for item in self.intents],
            "constraint_rounds": thaw_json(self.constraint_rounds),
            "scenario_ids": list(self.scenario_ids),
            "revision_count": self.revision_count,
            "packet_id": self.packet_id,
            "prompt_version": self.prompt_version,
            "response_digests": list(self.response_digests),
            "guardrail_errors": list(self.guardrail_errors),
            "telemetry": thaw_json(self.telemetry),
            "rejected_alternatives": thaw_json(self.rejected_alternatives),
        }


__all__ = [
    "AiPlanningRun", "DesignIntent", "EvidencePacket", "RoutePolicy", "TaskKind",
    "canonical_digest", "freeze_json", "thaw_json",
]
