"""Offline inference through Ollama's structured JSON API (no cloud fallback)."""
from __future__ import annotations

import json
from urllib.request import Request, build_opener, ProxyHandler

DEFAULT_ENDPOINT = "http://127.0.0.1:11434"
MODEL_CATALOG = [
    {"id": "qwen3:4b", "label": "Qwen3 4B · 推荐", "download_gb": 2.5},
    {"id": "qwen3:1.7b", "label": "Qwen3 1.7B · 快速复核", "download_gb": 1.4},
    {"id": "qwen3:0.6b", "label": "Qwen3 0.6B · 低内存试用", "download_gb": 0.52},
    {"id": "qwen3:8b", "label": "Qwen3 8B · 深度复核", "download_gb": 5.2},
]


def installation_help(model="qwen3:4b"):
    if model not in {entry["id"] for entry in MODEL_CATALOG}:
        raise ValueError("请选择支持的本地模型")
    return {
        "download_url": "https://ollama.com/download",
        "documentation_url": "https://docs.ollama.com/windows",
        "command": f"ollama pull {model}",
        "platforms": {
            "windows": {
                "label": "Windows · PowerShell",
                "steps": [
                    {"label": "1. 打开官方下载页，完成 Ollama 安装。已安装可跳过。",
                     "command": "Start-Process 'https://ollama.com/download/windows'"},
                    {"label": "2. 在 PowerShell 粘贴整段命令：检测安装、启动服务并下载所选模型。",
                     "command": "& {\n"
                     "  $ollamaCommand = Get-Command ollama -ErrorAction SilentlyContinue\n"
                     "  $ollamaExe = if ($ollamaCommand) { $ollamaCommand.Source } else { Join-Path $env:LOCALAPPDATA 'Programs\\Ollama\\ollama.exe' }\n"
                     "  if (-not (Test-Path -LiteralPath $ollamaExe)) { throw 'Install Ollama first, then open a new PowerShell window and retry.' }\n"
                     "  try { $null = Invoke-RestMethod 'http://127.0.0.1:11434/api/tags' -TimeoutSec 2 }\n"
                     "  catch { Start-Process -FilePath $ollamaExe -ArgumentList 'serve' -WindowStyle Hidden }\n"
                     "  $ollamaReady = $false\n"
                     "  for ($attempt = 0; $attempt -lt 30; $attempt++) {\n"
                     "    try { $null = Invoke-RestMethod 'http://127.0.0.1:11434/api/tags' -TimeoutSec 2; $ollamaReady = $true; break }\n"
                     "    catch { Start-Sleep -Seconds 1 }\n"
                     "  }\n"
                     "  if (-not $ollamaReady) { throw 'Ollama did not start. Open Ollama and retry.' }\n"
                     f"  & $ollamaExe pull '{model}'\n"
                     "  if ($LASTEXITCODE -ne 0) { throw 'Model download failed. Check the network and retry.' }\n"
                     "}"},
                ],
            },
            "linux": {
                "label": "Linux · Bash / sh",
                "steps": [
                    {"label": "1. 在 Linux 终端安装 Ollama（需要 curl，安装时可能要求 sudo 密码）；已安装可跳过。",
                     "command": "curl -fsSL https://ollama.com/install.sh | sh"},
                    {"label": "2. 启动服务并保持此终端打开。若 Ollama 服务已运行，可跳过。",
                     "command": "ollama serve"},
                    {"label": "3. 另开一个终端，下载所选模型。",
                     "command": f"ollama pull {model}"},
                ],
            },
        },
        "steps": "1. 下载并安装 Ollama，启动应用。2. 在终端执行模型下载命令。3. 返回并点击检测本地模型。离线转换无需安装 LLM；仅首次安装需要网络。",
    }


def request_json(path, payload=None, *, endpoint=DEFAULT_ENDPOINT, timeout=5):
    # This product's offline mode intentionally accepts only loopback endpoints.
    from urllib.parse import urlsplit
    url = urlsplit(endpoint)
    if url.scheme != "http" or url.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("离线模型地址必须是本机 HTTP 服务")
    data = json.dumps(payload).encode() if payload is not None else None
    req = Request(endpoint.rstrip("/") + path, data=data,
                  headers={"Content-Type": "application/json"})
    with build_opener(ProxyHandler({})).open(req, timeout=timeout) as response:
        return json.load(response)


def model_status(endpoint=DEFAULT_ENDPOINT):
    try:
        tags = request_json("/api/tags", endpoint=endpoint).get("models", [])
        installed = {m["name"]: m for m in tags}
        return {"available": True, "endpoint": endpoint, "error": None, "installation": installation_help(),
                "models": [{**m, "installation": installation_help(m["id"]), "installed": m["id"] in installed,
                            "digest": installed.get(m["id"], {}).get("digest")}
                           for m in MODEL_CATALOG]}
    except Exception as ex:
        return {"available": False, "endpoint": endpoint, "error": str(ex), "installation": installation_help(),
                "models": [{**m, "installation": installation_help(m["id"]), "installed": False} for m in MODEL_CATALOG]}


def require_model(model, endpoint=DEFAULT_ENDPOINT):
    state = model_status(endpoint)
    if not state["available"]:
        raise ValueError("本地 Ollama 未运行：" + state["error"])
    if not any(m["id"] == model and m["installed"] for m in state["models"]):
        raise ValueError(f"模型 {model} 未安装。请先运行 ollama pull {model}")
    return state


def chat_json(
    model, system, prompt, *, endpoint=DEFAULT_ENDPOINT, timeout=120,
    schema=None, telemetry=None, options=None,
):
    defaults = {"temperature": 0, "seed": 42, "num_predict": 384, "num_ctx": 4096}
    allowed = set(defaults)
    overrides = {} if options is None else dict(options)
    unknown = set(overrides) - allowed
    if unknown:
        raise ValueError(f"不支持的本地模型选项：{sorted(unknown)}")
    merged_options = {**defaults, **overrides}
    if merged_options["temperature"] != 0:
        raise ValueError("结构化设计推理温度必须为 0")
    for name in ("seed", "num_predict", "num_ctx"):
        if isinstance(merged_options[name], bool) or not isinstance(merged_options[name], int) or merged_options[name] <= 0:
            raise ValueError(f"本地模型选项 {name} 必须为正整数")
    result = request_json("/api/chat", {
        "model": model, "stream": False, "think": False, "format": schema or "json",
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": prompt}],
        "options": merged_options,
        "keep_alive": "10m",
    }, endpoint=endpoint, timeout=timeout)
    if telemetry is not None:
        telemetry.append({key: result.get(key) for key in (
            "total_duration", "load_duration", "prompt_eval_count", "prompt_eval_duration",
            "eval_count", "eval_duration", "done_reason")})
    if result.get("done_reason") == "length":
        raise ValueError("模型输出达到 token 上限，不能作为完整证据")
    return result.get("message", {}).get("content", "")
