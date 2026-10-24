"""OpenAI-compatible model transport shared by every host; secrets stay in memory."""
from __future__ import annotations

import json
import os
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # Never forward an Authorization header to another location.


def settings(base_url=None, api_key=None):
    configured = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    base = (base_url or configured).strip().rstrip("/")
    url = urlsplit(base)
    if (not url.hostname or url.username or url.password or url.query or url.fragment
            or (url.scheme != "https" and not (url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "::1"}))):
        raise ValueError("API 地址须为 HTTPS Base URL（本机服务可用 HTTP），不含密钥、查询参数或账号。")
    # An environment secret may only be sent to its configured service.
    key = api_key or (os.environ.get("OPENAI_API_KEY", "") if base == configured else "")
    if not key or any(c in key for c in "\r\n"):
        raise ValueError("请填写此 API 服务的密钥，或在服务端配置匹配的 OPENAI_BASE_URL / OPENAI_API_KEY。")
    return base, key


def public_settings():
    return {"base_url": os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1"),
            "configured": bool(os.environ.get("OPENAI_API_KEY")), "model": os.environ.get("OPENAI_MODEL", "")}


def request(path, *, base_url=None, api_key=None, payload=None, timeout=45):
    base, key = settings(base_url, api_key)
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    req = Request(base + path, data=body, headers={"Authorization": "Bearer " + key,
                  "Content-Type": "application/json", "User-Agent": "FiberWeave/0.7"})
    try:
        with build_opener(_NoRedirect()).open(req, timeout=timeout) as response:
            return json.load(response)
    except HTTPError as ex:
        raise ValueError(f"模型 API 返回 HTTP {ex.code}，请检查地址、密钥、模型权限及余额。") from None
    except (URLError, TimeoutError, OSError):
        raise ValueError("模型 API 连接失败或超时，请检查网络与服务地址。") from None
    except (ValueError, TypeError):
        raise ValueError("模型 API 返回的内容不是有效 JSON。") from None


def list_models(base_url=None, api_key=None):
    data = request("/models", base_url=base_url, api_key=api_key, timeout=20)
    return sorted({m["id"] for m in data.get("data", []) if isinstance(m, dict) and isinstance(m.get("id"), str)})


def chat_json(model, system, prompt, *, base_url=None, api_key=None, schema=None, timeout=45, telemetry=None, max_tokens=1024):
    if not model or len(model) > 200:
        raise ValueError("请选择或填写 API 模型 ID。")
    started = time.perf_counter()
    result = request("/chat/completions", base_url=base_url, api_key=api_key, timeout=timeout, payload={
        "model": model, "stream": False, "max_tokens": max_tokens,
        "response_format": {"type": "json_object"},
        "messages": [{"role": "system", "content": system + "\nReturn one JSON object matching this schema: " + json.dumps(schema or {"type": "object"})},
                     {"role": "user", "content": prompt}],
    })
    choices = result.get("choices") or []
    if not choices or choices[0].get("finish_reason") in {"length", "content_filter"}:
        raise ValueError("API 未返回完整回答，不能作为复核证据。")
    content = choices[0].get("message", {}).get("content")
    if not isinstance(content, str):
        raise ValueError("API 回答不含文本 JSON。")
    try:
        if not isinstance(json.loads(content), dict):
            raise ValueError()
    except ValueError:
        raise ValueError("API 回答不是 JSON 对象，已保留规则结果。") from None
    if telemetry is not None:
        telemetry.append({"provider": "api", "model": result.get("model", model),
                          "wall_seconds": round(time.perf_counter()-started, 3), "usage": result.get("usage", {})})
    return content


def test_model(model, base_url=None, api_key=None):
    timing = []
    content = chat_json(model, "You verify telecom CAD source evidence. Do not invent identifiers.",
        'Test evidence: a Point has the dedicated TYPE attribute FAT. Return {"status":"ok","source_type":"FAT","business_layer":"BOITE"}.',
        base_url=base_url, api_key=api_key, schema={"type": "object", "required": ["status", "source_type", "business_layer"]}, telemetry=timing)
    answer = json.loads(content)
    if any(answer.get(k) != v for k, v in {"status": "ok", "source_type": "FAT", "business_layer": "BOITE"}.items()):
        raise ValueError("API 已返回回答，但未通过本次结构化语义示例检查。")
    return {"status": "passed", "requested_model": model, "response": answer, **timing[0]}
