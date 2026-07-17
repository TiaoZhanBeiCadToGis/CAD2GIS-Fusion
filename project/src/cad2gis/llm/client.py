"""Optional OpenAI-compatible resolver for grouped unknown CAD signatures.

It is intentionally not called by the baseline pipeline until a fixed evaluation
shows that it improves a frozen error class.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import httpx

from cad2gis.contracts import ConfidenceLevel, DecisionSource, Evidence, SemanticCandidate
from cad2gis.domain.ftth.profile import FTTHProfile
from cad2gis.settings import LLMSettings


class OpenAICompatibleResolver:
    def __init__(self, settings: LLMSettings, schema_path: Path) -> None:
        if not settings.enabled:
            raise ValueError("LLM 已关闭；不能创建 LLM 解析器。")
        if not settings.base_url or not settings.model:
            raise ValueError("启用 LLM 时必须配置 base_url 和 model。")
        self.settings = settings
        self.schema = json.loads(schema_path.read_text(encoding="utf-8"))

    def resolve_signature(self, signature: dict[str, Any]) -> dict[str, Any]:
        api_key = os.getenv(self.settings.api_key_env, "")
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        payload = {
            "model": self.settings.model,
            "temperature": 0,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "你是通信 CAD 方言辅助分类器。只能输出符合给定 JSON schema 的候选；"
                        "无法判断必须标记 UNRESOLVED 并要求复核。ZNRO/ZPM 仅允许用于明确的服务区面边界，"
                        "不得从 HUB、OLT、FDT 等设备点凭空推断服务区几何。"
                    ),
                },
                {"role": "user", "content": json.dumps(signature, ensure_ascii=False)},
            ],
            "response_format": {"type": "json_schema", "json_schema": {"name": "ftth_signature", "schema": self.schema}},
        }
        url = self.settings.base_url.rstrip("/") + "/chat/completions"
        response = httpx.post(url, headers=headers, json=payload, timeout=self.settings.timeout_seconds)
        response.raise_for_status()
        content = response.json()["choices"][0]["message"]["content"]
        return json.loads(content)


def resolve_unresolved_candidates(
    candidates: list[SemanticCandidate], resolver: OpenAICompatibleResolver, profile: FTTHProfile, cache_path: Path | None = None
) -> list[SemanticCandidate]:
    """Resolve one representative per unknown signature and apply only valid results.

    The LLM never changes coordinates, and its output remains in the review queue.
    """
    cache = _load_cache(cache_path)
    changed = False
    grouped: dict[str, list[SemanticCandidate]] = {}
    for candidate in candidates:
        if candidate.target_layer != "UNRESOLVED":
            continue
        evidence_value = candidate.evidence[0].value if candidate.evidence else {}
        signature = json.dumps(evidence_value, ensure_ascii=False, sort_keys=True, default=str)
        grouped.setdefault(signature, []).append(candidate)
    for signature, members in grouped.items():
        payload = {"signature_id": signature, "signature": json.loads(signature)}
        response = cache.get(signature)
        if response is None:
            try:
                response = resolver.resolve_signature(payload)
            except (httpx.HTTPError, KeyError, ValueError, json.JSONDecodeError):
                continue
            cache[signature] = response
            changed = True
        target = str(response.get("target_layer", "UNRESOLVED")).upper()
        if target not in profile.layers:
            continue
        for candidate in members:
            geometry_type = candidate.geometry.get("type") if candidate.geometry else None
            if geometry_type != profile.layers[target].geometry:
                continue
            candidate.target_layer = target
            candidate.attributes.update(response.get("candidate_attributes", {}))
            candidate.evidence.append(Evidence("llm_signature_resolution", response.get("reason", ""), "llm_signature", (candidate.source.handle,)))
            candidate.confidence = ConfidenceLevel.MEDIUM
            candidate.decision_source = DecisionSource.LLM
            candidate.review_required = True
    if changed and cache_path:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")
    return candidates


def _load_cache(cache_path: Path | None) -> dict[str, dict[str, Any]]:
    if not cache_path or not cache_path.exists():
        return {}
    try:
        payload = json.loads(cache_path.read_text(encoding="utf-8"))
        return payload if isinstance(payload, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}
