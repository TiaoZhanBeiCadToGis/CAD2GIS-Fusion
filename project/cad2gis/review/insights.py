"""Local-model suggestions that cannot alter deterministic review findings."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from hashlib import sha256
import json
from types import MappingProxyType
from typing import Any

from .models import ReviewRun


_STATUSES = {"INFO", "WARNING", "SUGGESTION", "NEEDS_REVIEW"}
_ITEM_KEYS = {
    "status", "summary", "finding_refs", "rule_refs", "object_refs",
    "standard_refs", "rationale", "needs_human_review",
}


class SoftInsightError(ValueError):
    pass


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _strings(value: Any, name: str) -> tuple[str, ...]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise SoftInsightError(f"INSIGHT_SCHEMA_INVALID: {name}")
    result = tuple(str(item).strip() for item in value)
    if not result or any(not item for item in result) or len(set(result)) != len(result):
        raise SoftInsightError(f"INSIGHT_SCHEMA_INVALID: {name}")
    return result


@dataclass(frozen=True, slots=True)
class SoftInsight:
    insight_id: str
    decision_authority: str
    status: str
    summary: str
    finding_refs: tuple[str, ...]
    rule_refs: tuple[str, ...]
    object_refs: tuple[str, ...]
    standard_refs: tuple[str, ...]
    rationale: str
    needs_human_review: bool

    def to_record(self) -> dict[str, Any]:
        return {
            "insight_id": self.insight_id,
            "decision_authority": self.decision_authority,
            "status": self.status,
            "summary": self.summary,
            "finding_refs": list(self.finding_refs),
            "rule_refs": list(self.rule_refs),
            "object_refs": list(self.object_refs),
            "standard_refs": list(self.standard_refs),
            "rationale": self.rationale,
            "needs_human_review": self.needs_human_review,
        }


@dataclass(frozen=True, slots=True)
class SoftInsightRun:
    run_id: str
    review_run_id: str
    decision_authority: str
    actual_model_inference: bool
    model: str
    model_digest: str
    standard_chunk_ids: tuple[str, ...]
    response_sha256: str
    items: tuple[SoftInsight, ...]
    telemetry: Mapping[str, Any]

    def to_record(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "review_run_id": self.review_run_id,
            "decision_authority": self.decision_authority,
            "actual_model_inference": self.actual_model_inference,
            "model": self.model,
            "model_digest": self.model_digest,
            "standard_chunk_ids": list(self.standard_chunk_ids),
            "response_sha256": self.response_sha256,
            "items": [item.to_record() for item in self.items],
            "telemetry": dict(self.telemetry),
        }


def _validate_item(record, review_run: ReviewRun, chunk_ids: set[str]) -> SoftInsight:
    if not isinstance(record, Mapping) or set(record) != _ITEM_KEYS:
        raise SoftInsightError("INSIGHT_SCHEMA_INVALID: item keys")
    status = str(record["status"]).strip().upper()
    if status not in _STATUSES or record["needs_human_review"] is not True:
        raise SoftInsightError("INSIGHT_SCHEMA_INVALID: status or review flag")
    finding_refs = _strings(record["finding_refs"], "finding_refs")
    rule_refs = _strings(record["rule_refs"], "rule_refs")
    object_refs = _strings(record["object_refs"], "object_refs")
    standard_refs = _strings(record["standard_refs"], "standard_refs")
    known_findings = {item.finding_id for item in review_run.findings}
    known_rules = {item.rule_id for item in review_run.findings}
    known_objects = {ref for item in review_run.findings for ref in item.feature_refs}
    if (
        not set(finding_refs) <= known_findings
        or not set(rule_refs) <= known_rules
        or not set(object_refs) <= known_objects
        or not set(standard_refs) <= chunk_ids
    ):
        raise SoftInsightError("INSIGHT_REFERENCE_INVALID")
    summary = str(record["summary"]).strip()
    rationale = str(record["rationale"]).strip()
    if not summary or not rationale:
        raise SoftInsightError("INSIGHT_SCHEMA_INVALID: text")
    identity = {
        **dict(record),
        "review_run_id": review_run.review_run_id,
    }
    return SoftInsight(
        insight_id="SI-" + sha256(_canonical(identity).encode()).hexdigest()[:20].upper(),
        decision_authority="LOCAL_LLM",
        status=status,
        summary=summary,
        finding_refs=finding_refs,
        rule_refs=rule_refs,
        object_refs=object_refs,
        standard_refs=standard_refs,
        rationale=rationale,
        needs_human_review=True,
    )


def generate_soft_insights(review_run: ReviewRun, retriever, model_client) -> SoftInsightRun:
    eligible_findings = tuple(item for item in review_run.findings if item.feature_refs)
    chunks = []
    for finding in eligible_findings:
        found = retriever.retrieve_for_finding(finding, review_run.profile)
        chunks.extend(found)
    unique_chunks = {
        chunk.chunk_id: chunk for chunk in chunks if getattr(chunk, "extraction_status", None) == "EXTRACTED"
    }
    chunk_records = [unique_chunks[key].to_record() for key in sorted(unique_chunks)]
    prompt = _canonical({
        "task": (
            "Return optional soft review insights. Use only supplied refs. "
            "Every item needs human review and cannot change hard-rule status."
        ),
        "findings": [item.to_record() for item in eligible_findings],
        "standard_chunks": chunk_records,
    })
    schema = {
        "type": "object",
        "properties": {"insights": {"type": "array", "maxItems": 6, "items": {"type": "object"}}},
        "required": ["insights"],
        "additionalProperties": False,
    }
    telemetry: list[dict[str, Any]] = []
    transport = getattr(model_client, "chat_json", model_client)
    model = str(getattr(model_client, "model", "qwen3:4b"))
    model_digest = str(getattr(model_client, "model_digest", "MODEL_DIGEST_NOT_AVAILABLE"))
    try:
        raw = transport(
            model,
            "You provide non-authoritative telecom review suggestions. Return JSON only.",
            prompt,
            schema=schema,
            options={"temperature": 0, "seed": 42, "num_predict": 768, "num_ctx": 8192},
            telemetry=telemetry,
            timeout=120,
        )
        payload = json.loads(raw)
    except Exception as exc:
        raise SoftInsightError(f"INSIGHT_MODEL_ERROR:{type(exc).__name__}") from exc
    if not isinstance(payload, Mapping) or set(payload) != {"insights"}:
        raise SoftInsightError("INSIGHT_SCHEMA_INVALID: response")
    records = payload["insights"]
    if not isinstance(records, list) or len(records) > 6:
        raise SoftInsightError("INSIGHT_SCHEMA_INVALID: insights")
    items = tuple(_validate_item(item, review_run, set(unique_chunks)) for item in records)
    response_hash = sha256(raw.encode("utf-8")).hexdigest().upper()
    identity = {
        "review_run_id": review_run.review_run_id,
        "model_digest": model_digest,
        "standard_chunk_ids": sorted(unique_chunks),
        "response_sha256": response_hash,
    }
    return SoftInsightRun(
        run_id="SIR-" + sha256(_canonical(identity).encode()).hexdigest()[:20].upper(),
        review_run_id=review_run.review_run_id,
        decision_authority="LOCAL_LLM",
        actual_model_inference=True,
        model=model,
        model_digest=model_digest,
        standard_chunk_ids=tuple(sorted(unique_chunks)),
        response_sha256=response_hash,
        items=items,
        telemetry=MappingProxyType(dict(telemetry[-1] if telemetry else {})),
    )


__all__ = ["SoftInsight", "SoftInsightError", "SoftInsightRun", "generate_soft_insights"]
