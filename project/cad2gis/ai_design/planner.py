"""Schema-bound local AI planner with a two-revision hard limit."""

from __future__ import annotations

from collections.abc import Mapping
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from time import perf_counter
from typing import Any

import yaml

from cad2gis import local_models

from .guardrails import AiGuardrailError, validate_design_intent
from .models import AiPlanningRun, DesignIntent, EvidencePacket, thaw_json


_PROJECT_ROOT = Path(__file__).resolve().parents[2]


_INTENT_PROPERTIES = {
    "task_kind": {"enum": ["PREMISE_CONNECTION", "CABLE_REPAIR", "ROUTE_OPTIMIZATION"]},
    "target_refs": {"type": "array", "items": {"type": "string"}, "minItems": 1},
    "anchor_refs": {"type": "array", "items": {"type": "string"}, "minItems": 1},
    "via_refs": {"type": "array", "items": {"type": "string"}},
    "route_policy": {"enum": ["REUSE_FIRST", "SHORTEST_VALID", "MIN_NEW_BUILD", "BALANCED"]},
    "proposed_actions": {"type": "array", "items": {"type": "object"}, "minItems": 1},
    "assumptions": {"type": "array", "items": {"type": "string"}},
    "blocking_inputs": {"type": "array", "items": {"type": "string"}},
    "standard_refs": {"type": "array", "items": {"type": "string"}, "minItems": 1},
    "evidence_refs": {"type": "array", "items": {"type": "string"}, "minItems": 1},
    "rationale": {"type": "string", "minLength": 1},
    "expected_benefits": {"type": "array", "items": {"type": "string"}, "minItems": 1},
    "risks": {"type": "array", "items": {"type": "string"}},
    "alternative_rank": {"type": "integer", "minimum": 1, "maximum": 3},
}
PLANNER_RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "alternatives": {
            "type": "array",
            "minItems": 1,
            "maxItems": 3,
            "items": {
                "type": "object",
                "properties": _INTENT_PROPERTIES,
                "required": list(_INTENT_PROPERTIES),
                "additionalProperties": False,
            },
        }
    },
    "required": ["alternatives"],
    "additionalProperties": False,
}


class AiPlanningError(RuntimeError):
    pass


def load_planner_config(path: str | Path) -> dict[str, Any]:
    payload = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(payload, Mapping):
        raise ValueError("AI_PLANNER_CONFIG_INVALID")
    result = dict(payload)
    index_path = Path(str(result.get("knowledge_index_path") or ""))
    if str(index_path) and not index_path.is_absolute():
        result["knowledge_index_path"] = str((_PROJECT_ROOT / index_path).resolve())
    return result


class AiPlanner:
    def __init__(self, model_client=None, config: Mapping[str, Any] | None = None) -> None:
        self.client = model_client or local_models
        self.config = dict(config or {})
        self.model = str(self.config.get("model") or "qwen3:4b")
        self.model_digest = str(self.config.get("model_digest") or self._discover_model_digest())
        self.knowledge_index_path = Path(
            self.config.get("knowledge_index_path")
            or _PROJECT_ROOT / "data" / "temp" / "knowledge" / "review-knowledge.sqlite3"
        ).resolve()
        self.index_digest = str(
            self.config.get("knowledge_index_digest") or self._discover_index_digest()
        )
        self.prompt_version = str(self.config.get("prompt_version") or "ai-design-v1")
        self.max_revisions = int(self.config.get("max_revisions", 2))
        if self.max_revisions != 2:
            raise ValueError("AI planner max_revisions must remain 2")
        if int(self.config.get("max_alternatives", 3)) != 3:
            raise ValueError("AI planner max_alternatives must remain 3")
        self.max_standard_chunks = int(self.config.get("max_standard_chunks", 3))
        if not 1 <= self.max_standard_chunks <= 6:
            raise ValueError("AI planner max_standard_chunks must be between 1 and 6")
        self._packets: dict[str, EvidencePacket] = {}

    def _discover_model_digest(self) -> str:
        status = local_models.model_status()
        for item in status.get("models", []):
            if item.get("id") == self.model and item.get("installed") and item.get("digest"):
                return str(item["digest"])
        return "MODEL_DIGEST_NOT_AVAILABLE"

    def _discover_index_digest(self) -> str:
        if not self.knowledge_index_path.is_file():
            return "KNOWLEDGE_INDEX_NOT_AVAILABLE"
        try:
            with sqlite3.connect(
                f"file:{self.knowledge_index_path.as_posix()}?mode=ro", uri=True
            ) as connection:
                value = connection.execute(
                    "SELECT value FROM manifest WHERE key = 'digest'"
                ).fetchone()
            return str(json.loads(value[0])) if value else "KNOWLEDGE_INDEX_DIGEST_MISSING"
        except (json.JSONDecodeError, OSError, sqlite3.Error):
            return "KNOWLEDGE_INDEX_INVALID"

    def standard_chunks_for(self, workspace, selected_gap_ids):
        if not self.knowledge_index_path.is_file():
            raise AiPlanningError("AI_KNOWLEDGE_INDEX_NOT_AVAILABLE")
        from cad2gis.design.gaps import GapKind
        from cad2gis.knowledge.retriever import retrieve

        package, _conversion, profile = workspace._load_or_freeze_input()
        inventory = workspace._validated_inventory(package, profile)
        selected = inventory.select(selected_gap_ids)
        kinds = {gap.kind for gap in selected}
        queries = (
            ("光缆 接入", "入户 光缆")
            if GapKind.UNCONNECTED_PREMISE in kinds
            else ("线路 光缆", "光缆")
        )
        object_types = sorted({
            *(gap.layer for gap in selected if gap.layer),
            "CABLE",
        })
        rule_ids = sorted({gap.rule_id for gap in selected}) or ["*"]
        for query in queries:
            chunks = retrieve(
                self.knowledge_index_path,
                query,
                profile=inventory.profile,
                object_types=object_types,
                rule_ids=rule_ids,
                limit=self.max_standard_chunks,
            )
            if chunks:
                return tuple(chunks[:self.max_standard_chunks])
        raise AiPlanningError("AI_STANDARD_EVIDENCE_NOT_FOUND")

    def _options(self) -> dict[str, int | float]:
        return {
            "temperature": self.config.get("temperature", 0),
            "seed": int(self.config.get("seed", 42)),
            "num_predict": int(self.config.get("num_predict", 1024)),
            "num_ctx": int(self.config.get("num_ctx", 8192)),
        }

    @staticmethod
    def _prompt(
        packet: EvidencePacket,
        *,
        previous: tuple[DesignIntent, ...] = (),
        feedback: Mapping[str, Any] | None = None,
        guardrail_errors: tuple[str, ...] = (),
    ) -> str:
        payload: dict[str, Any] = {
            "task": (
                "Using only evidence_packet, propose at most three design intents. "
                "Copy all references exactly. Do not output coordinates, geometry, formal business codes, "
                "or numeric values not copied from a referenced fact object."
            ),
            "evidence_packet": packet.to_record(),
        }
        if previous:
            payload["previous_intents"] = [item.to_record() for item in previous]
        if feedback is not None:
            payload["constraint_feedback"] = thaw_json(feedback)
        if guardrail_errors:
            payload["guardrail_correction"] = list(guardrail_errors)
        return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

    def _call(self, prompt: str) -> tuple[str, dict[str, Any]]:
        transport = getattr(self.client, "chat_json", self.client)
        model_telemetry: list[dict[str, Any]] = []
        started = perf_counter()
        raw = transport(
            self.model,
            (
                "You are an evidence-bound telecom design planner. Return only schema-valid JSON. "
                "Never infer identifiers, coordinates, capacities, CRS, or formal engineering truth."
            ),
            prompt,
            schema=PLANNER_RESPONSE_SCHEMA,
            options=self._options(),
            telemetry=model_telemetry,
            timeout=int(self.config.get("timeout_seconds", 120)),
        )
        elapsed_ms = round((perf_counter() - started) * 1000, 3)
        if not isinstance(raw, str) or not raw.strip():
            raise ValueError("AI_EMPTY_RESPONSE")
        telemetry = {"elapsed_ms": elapsed_ms, "model": self.model}
        if model_telemetry:
            telemetry["ollama"] = model_telemetry[-1]
        return raw, telemetry

    @staticmethod
    def _validate_response(
        raw: str, packet: EvidencePacket,
    ) -> tuple[tuple[DesignIntent, ...], tuple[str, ...], tuple[dict[str, Any], ...]]:
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            return (), (f"AI_JSON_INVALID:{exc.msg}",), ()
        if not isinstance(payload, Mapping) or set(payload) != {"alternatives"}:
            return (), ("AI_SCHEMA_INVALID:response root",), ()
        alternatives = payload["alternatives"]
        if not isinstance(alternatives, list) or not 1 <= len(alternatives) <= 3:
            return (), ("AI_SCHEMA_INVALID:alternatives",), ()
        accepted: list[DesignIntent] = []
        errors: list[str] = []
        rejected: list[dict[str, Any]] = []
        response_digest = sha256(raw.encode("utf-8")).hexdigest().upper()
        for index, alternative in enumerate(alternatives, start=1):
            try:
                accepted.append(validate_design_intent(alternative, packet))
            except (AiGuardrailError, TypeError, ValueError) as exc:
                error = str(exc)
                errors.append(error)
                rejected.append({
                    "alternative_index": index,
                    "error": error,
                    "response_sha256": response_digest,
                })
        return tuple(accepted), tuple(errors), tuple(rejected)

    def _make_run(
        self,
        packet: EvidencePacket,
        *,
        status: str,
        actual: bool,
        intents: tuple[DesignIntent, ...],
        revision_count: int,
        constraint_rounds=(),
        response_digests=(),
        guardrail_errors=(),
        telemetry=(),
        rejected_alternatives=(),
    ) -> AiPlanningRun:
        return AiPlanningRun.create(
            status=status,
            actual_model_inference=actual,
            model=self.model,
            model_digest=self.model_digest,
            knowledge_index_digest=self.index_digest,
            intents=intents,
            constraint_rounds=tuple(constraint_rounds),
            scenario_ids=(),
            revision_count=revision_count,
            packet_id=packet.packet_id,
            prompt_version=self.prompt_version,
            response_digests=tuple(response_digests),
            guardrail_errors=tuple(guardrail_errors),
            telemetry=tuple(telemetry),
            rejected_alternatives=tuple(rejected_alternatives),
        )

    def plan(self, packet: EvidencePacket) -> AiPlanningRun:
        run = self._infer(packet, revision_count=0)
        self._packets[run.run_id] = packet
        return run

    def plan_with_feedback(
        self, packet: EvidencePacket, feedback: Mapping[str, Any]
    ) -> AiPlanningRun:
        """Start a new immutable run with an evidence-bound user adjustment."""
        if not isinstance(feedback, Mapping) or not feedback:
            raise AiPlanningError("AI_USER_FEEDBACK_INVALID")
        run = self._infer(packet, revision_count=0, feedback=feedback)
        self._packets[run.run_id] = packet
        return run

    def _infer(
        self,
        packet: EvidencePacket,
        *,
        revision_count: int,
        previous: tuple[DesignIntent, ...] = (),
        feedback: Mapping[str, Any] | None = None,
        prior: AiPlanningRun | None = None,
    ) -> AiPlanningRun:
        rounds = list(prior.constraint_rounds if prior else ())
        response_digests = list(prior.response_digests if prior else ())
        errors = list(prior.guardrail_errors if prior else ())
        telemetry = list(prior.telemetry if prior else ())
        rejected = list(prior.rejected_alternatives if prior else ())
        if feedback is not None:
            rounds.append(feedback)
        actual = bool(prior and prior.actual_model_inference)
        correction_errors: tuple[str, ...] = ()
        attempts = 0
        current_revision = revision_count
        while True:
            prompt = self._prompt(
                packet, previous=previous, feedback=feedback,
                guardrail_errors=correction_errors,
            )
            try:
                raw, call_telemetry = self._call(prompt)
            except Exception as exc:
                errors.append(f"AI_MODEL_ERROR:{type(exc).__name__}")
                return self._make_run(
                    packet, status="FAILED", actual=actual, intents=(),
                    revision_count=current_revision, constraint_rounds=rounds,
                    response_digests=response_digests, guardrail_errors=errors,
                    telemetry=telemetry, rejected_alternatives=rejected,
                )
            actual = True
            digest = sha256(raw.encode("utf-8")).hexdigest().upper()
            response_digests.append(digest)
            telemetry.append(call_telemetry)
            intents, current_errors, current_rejected = self._validate_response(raw, packet)
            errors.extend(current_errors)
            rejected.extend(current_rejected)
            if intents:
                return self._make_run(
                    packet, status="PLANNED", actual=actual, intents=intents,
                    revision_count=current_revision, constraint_rounds=rounds,
                    response_digests=response_digests, guardrail_errors=errors,
                    telemetry=telemetry, rejected_alternatives=rejected,
                )
            if attempts >= 1 or current_revision >= self.max_revisions:
                return self._make_run(
                    packet, status="FAILED", actual=actual, intents=(),
                    revision_count=current_revision, constraint_rounds=rounds,
                    response_digests=response_digests, guardrail_errors=errors,
                    telemetry=telemetry, rejected_alternatives=rejected,
                )
            attempts += 1
            current_revision += 1
            correction_errors = current_errors or ("AI_SCHEMA_INVALID",)
            rounds.append({"kind": "GUARDRAIL_CORRECTION", "errors": list(correction_errors)})

    def revise(self, run: AiPlanningRun, constraint_feedback: Mapping[str, Any]) -> AiPlanningRun:
        if run.revision_count >= self.max_revisions:
            raise AiPlanningError("AI_REVISION_LIMIT")
        packet = self._packets.get(run.run_id)
        if packet is None:
            raise AiPlanningError("AI_PACKET_NOT_AVAILABLE")
        revised = self._infer(
            packet,
            revision_count=run.revision_count + 1,
            previous=run.intents,
            feedback=constraint_feedback,
            prior=run,
        )
        self._packets[revised.run_id] = packet
        return revised


__all__ = ["AiPlanner", "AiPlanningError", "PLANNER_RESPONSE_SCHEMA", "load_planner_config"]
