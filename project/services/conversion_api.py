# -*- coding: utf-8 -*-
"""
conversion_api.py — CAD2GIS 对外 HTTP 服务(FastAPI 薄壳)

职责边界(README §12):本模块**只调用** cad2gis.pipeline.run(),不实现任何算法。
保证命令行(python -m cad2gis)与 HTTP 服务行为一致。

接口契约(锁死后,核心代码改动基本不牵连本文件):
  - 输入:POST /convert,multipart 上传文件 或 form 传本地路径,二选一
  - 输出:JSON,只含 ctx.summary() + health_report + stats 聚合字段,
          **不暴露 ctx.gis_features 等原始对象**(避免数据模型加字段牵连 API)
  - 产物:GIS 文件 + 审计报告落 data/output/<job_id>/,经 GET /files/ 下载

运行(项目根目录):
  pip install fastapi "uvicorn[standard]" python-multipart
  uvicorn services.conversion_api:app --reload --port 8000
  # 或:python -m services.conversion_api
"""

from __future__ import annotations

import json
import logging
import os
import sys
import threading
import asyncio
import zipfile
import subprocess
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

# 允许 `python services/conversion_api.py` 直接跑(把项目根加进 sys.path)
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from cad2gis.application import ConversionRequest, convert as convert_use_case  # noqa: E402
from cad2gis.context import PipelineCancelled  # noqa: E402
from cad2gis.utils import dump_json  # noqa: E402

logger = logging.getLogger(__name__)

OUTPUT_ROOT = _PROJECT_ROOT / "data" / "output"
SEMANTIC_PROFILES = {
    "auto": None,
    "morocco": _PROJECT_ROOT / "config" / "semantic_profiles" / "aga_alb_tr2.yaml",
    "indonesia": _PROJECT_ROOT / "config" / "semantic_profiles" / "gorontalo_dmph.yaml",
}

# HTTP tasks deliberately share the same application boundary as CLI/QGIS.
# A single worker protects GDAL/QGIS-adjacent libraries from concurrent access.
_JOBS: Dict[str, Dict[str, Any]] = {}
_JOBS_LOCK = threading.RLock()
_PIPELINE_LOCK = threading.Lock()

_STAGE_PROGRESS = (
    ("[层1]", 8),
    ("[层2]", 16),
    ("[层2.5]", 24),
    ("[层2.6]", 29),
    ("[层2.7]", 33),
    ("[层3]", 41),
    ("[层5a]", 49),
    ("[层3b]", 54),
    ("[层3e]", 59),
    ("[层3f]", 66),
    ("[层5c]", 71),
    ("[层5d]", 74),
    ("[层3c]", 77),
    ("[层3d]", 80),
    ("[层4]", 83),
    ("[层4b]", 86),
    ("[层4c]", 88),
    ("[融合审计]", 90),
    ("[层5b]", 93),
    ("[层6]", 96),
    ("[层7]", 98),
    ("[pipeline]", 99),
)

app = FastAPI(
    title="CAD2GIS 转换服务",
    description="电信工程 CAD(DWG/DXF)→ GIS 智能转换,FTTH 光纤到户。",
    version="0.5.0",
)


# ── 工具 ──────────────────────────────────────────────

def _new_job_id(stem: str) -> str:
    """job_id = 文件名 + 短随机后缀(避免同名碰撞)。"""
    safe = "".join(c for c in stem if c.isalnum() or c in "-_") or "job"
    return f"{safe}_{uuid.uuid4().hex[:8]}"


def _serialize_response(payload: Dict[str, Any]) -> Dict[str, Any]:
    """dump_json → json.loads 双保险,确保响应是纯 dict(兜底 dataclass/Path)。

    核心 run() 返回的 PipelineContext 里 health_report 是 dataclass、stats 可能
    含 Path,直接 JSONResponse 会炸;走 dump_json(json_default 兜底)再 loads 回来。
    """
    return json.loads(dump_json(payload, ensure_ascii=False))


def _list_outputs(out_dir: str) -> List[str]:
    """列产物目录下所有文件名(相对名,供 /files/ 下载)。"""
    d = Path(out_dir)
    if not d.is_dir():
        return []
    names = []
    for p in sorted(d.rglob("*")):
        if p.is_file():
            names.append(p.relative_to(d).as_posix())
    return names


def _run_pipeline(
    input_path: str,
    job_id: str,
    output_format: str,
    enable_llm: bool,
    *,
    keep_legend: bool = False,
    semantic_profile: Optional[str] = None,
    source_epsg: Optional[int] = None,
    target_epsg: Optional[int] = None,
    llm_model: Optional[str] = None,
    llm_provider: str = "ollama",
    llm_base_url: Optional[str] = None,
    llm_api_key: Optional[str] = None,
    on_progress=None,
) -> Dict[str, Any]:
    """调 run(),组装 JSON 响应(只吐聚合字段,不暴露原始对象)。"""
    out_dir = str(OUTPUT_ROOT / job_id)
    result = convert_use_case(ConversionRequest(
        input_path=input_path,
        output_dir=out_dir,
        output_format=output_format,
        enable_llm=enable_llm,
        llm_model=llm_model,
        llm_provider=llm_provider, llm_base_url=llm_base_url, llm_api_key=llm_api_key,
        keep_legend=keep_legend,
        semantic_profile=semantic_profile,
        source_epsg=source_epsg,
        target_epsg=target_epsg,
    ), on_progress=on_progress)

    # 只取 application result + health + 产物路径,不暴露 gis_features 原始对象
    resp = result.to_dict()
    resp["job_id"] = job_id
    _build_qgis_delivery(resp)
    resp["output_files"] = _list_outputs(out_dir)
    resp["download_base"] = f"/files/{job_id}"
    report_path = Path(result.report_json) if result.report_json else None
    if report_path and report_path.is_file():
        try:
            report = json.loads(report_path.read_text(encoding="utf-8"))
            resp["audit"] = {
                "crs": report.get("crs", {}),
                "counters": report.get("counters", {}),
                "health": report.get("health", {}),
                "layer_distribution": report.get("layer_distribution", {}),
                "findings": report.get("findings", [])[:20],
            }
        except (OSError, ValueError) as ex:
            logger.warning("审计摘要读取失败 job=%s: %s", job_id, ex)
    return _serialize_response(resp)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_optional_epsg(value: Optional[str], field_name: str) -> Optional[int]:
    if value is None or str(value).strip() == "":
        return None
    try:
        parsed = int(str(value).strip())
    except ValueError as ex:
        raise HTTPException(400, f"{field_name} 必须是 EPSG 整数") from ex
    if parsed <= 0:
        raise HTTPException(400, f"{field_name} 必须大于 0")
    return parsed


def _semantic_profile_path(profile: str) -> Optional[str]:
    key = str(profile or "auto").strip().lower()
    if key not in SEMANTIC_PROFILES:
        raise HTTPException(400, f"未知项目 profile: {profile}")
    path = SEMANTIC_PROFILES[key]
    return str(path) if path else None


def _job_snapshot(job_id: str) -> Dict[str, Any]:
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
        if not job and Path(job_id).name == job_id:
            saved = OUTPUT_ROOT / job_id / "job.json"
            if saved.is_file():
                job = json.loads(saved.read_text(encoding="utf-8"))
                if job.get("status") in {"queued", "running"}:
                    job.update(status="failed", error="服务重启中断了任务，请重新转换")
                _JOBS[job_id] = job
        if not job:
            raise HTTPException(404, f"任务不存在: {job_id}")
        payload = {key: value for key, value in job.items() if not key.startswith("_")}
        started = job.get("_started_monotonic")
        if job.get("elapsed_seconds") is not None:
            payload["elapsed_seconds"] = job["elapsed_seconds"]
        elif started:
            payload["elapsed_seconds"] = round(time.monotonic() - started, 1)
        else:
            payload["elapsed_seconds"] = 0.0
        return _serialize_response(payload)


def _set_job(job_id: str, **updates: Any) -> None:
    with _JOBS_LOCK:
        if job_id in _JOBS:
            _JOBS[job_id].update(updates)
            _JOBS[job_id]["updated_at"] = _utc_now()
            if updates.get("status") in {"completed", "failed", "cancelled"}:
                started = _JOBS[job_id].get("_started_monotonic")
                _JOBS[job_id]["elapsed_seconds"] = round(time.monotonic() - started, 2) if started else 0
            folder = OUTPUT_ROOT / job_id
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / "job.json"
            tmp = folder / "job.json.tmp"
            tmp.write_text(json.dumps(_job_snapshot(job_id), ensure_ascii=False), encoding="utf-8")
            tmp.replace(path)


def _progress_for_message(message: str, current: int) -> int:
    matched = [value for prefix, value in _STAGE_PROGRESS if message.startswith(prefix)]
    return max([current, *matched])


def _compact_job_result(result: Dict[str, Any]) -> Dict[str, Any]:
    """Keep polling responses small while retaining all user-facing evidence."""
    keys = (
        "job_id",
        "input_path",
        "output_dir",
        "output_format",
        "primary_output",
        "output_files",
        "download_base",
        "report_html",
        "report_json",
        "health",
        "audit",
        "stats",
        "qgis_build",
        "contract_version",
        "conversion_manifest",
        "publication_status",
        "total_primitives",
        "total_annotations",
        "total_cleaned",
        "total_semantic_results",
        "total_gis_features",
        "total_review_features",
        "total_network_nodes",
        "total_network_edges",
    )
    compact = {key: result[key] for key in keys if key in result}
    if "stats" in compact:
        compact["stats"] = {k: v for k, v in compact["stats"].items() if k in {
            "drawing_profile", "effective_auto_rate", "auto_conversion_rate",
            "llm_context", "semantic_evidence_gate", "review_workbench", "review_manifest",
            "automatic_acceptance_breakdown",
            "preprocess_timings_seconds", "crs_detection", "engine", "semantic_profile", "reviewed_drawing_match"}}
    return compact


def _execute_job(
    job_id: str,
    input_path: str,
    output_format: str,
    enable_llm: bool,
    keep_legend: bool,
    semantic_profile: Optional[str],
    source_epsg: Optional[int],
    target_epsg: Optional[int],
    llm_model: Optional[str] = None,
    llm_provider: str = "ollama",
    llm_base_url: Optional[str] = None,
    llm_api_key: Optional[str] = None,
) -> None:
    def check_cancelled() -> None:
        with _JOBS_LOCK:
            if _JOBS[job_id].get("cancel_requested"):
                raise PipelineCancelled("转换已取消")

    def report(message: str) -> None:
        with _JOBS_LOCK:
            job = _JOBS[job_id]
            check_cancelled()
            job["progress"] = _progress_for_message(message, int(job["progress"]))
            job["message"] = message
            job["logs"].append({"at": _utc_now(), "message": message})
            job["logs"] = job["logs"][-120:]
            job["updated_at"] = _utc_now()

    try:
        with _JOBS_LOCK:
            check_cancelled()
            _set_job(
                job_id,
                status="queued",
                stage="等待转换引擎",
                message="任务已进入本机队列",
            )
        with _PIPELINE_LOCK:
            # A cancelled queued job must never enter CAD parsing after the
            # previous job releases the engine. Keep the transition atomic.
            with _JOBS_LOCK:
                check_cancelled()
                _set_job(
                    job_id,
                    status="running",
                    stage="解析与语义重建",
                    progress=3,
                    message="转换引擎已接收任务",
                    started_at=_utc_now(),
                    _started_monotonic=time.monotonic(),
                )
            result = _run_pipeline(
                input_path,
                job_id,
                output_format,
                enable_llm,
                keep_legend=keep_legend,
                semantic_profile=semantic_profile,
                source_epsg=source_epsg,
                target_epsg=target_epsg,
                llm_model=llm_model,
                llm_provider=llm_provider, llm_base_url=llm_base_url, llm_api_key=llm_api_key,
                on_progress=report,
            )
        with _JOBS_LOCK:
            # Cancellation can arrive during final packaging, after the last
            # pipeline callback. Do not overwrite that request with success.
            check_cancelled()
            _set_job(
                job_id,
                status="completed",
                stage="转换完成",
                progress=100,
                message="GIS 产物与审计报告已生成",
                completed_at=_utc_now(),
                result=_compact_job_result(result),
            )
    except PipelineCancelled as ex:
        logger.info("异步转换已取消 job=%s", job_id)
        _set_job(
            job_id,
            status="cancelled",
            stage="转换已取消",
            message=str(ex),
            completed_at=_utc_now(),
        )
    except Exception as ex:
        logger.exception("异步转换失败 job=%s", job_id)
        _set_job(
            job_id,
            status="cancelled" if _JOBS[job_id].get("cancel_requested") else "failed",
            stage="转换失败",
            message=str(ex),
            error=str(ex),
            completed_at=_utc_now(),
        )


# ── 路由 ──────────────────────────────────────────────

@app.get("/", response_class=HTMLResponse)
def index() -> str:
    """极简上传表单(竞赛演示可直接在浏览器点)。"""
    return """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>CAD2GIS 转换服务</title>
<style>body{font-family:"Microsoft YaHei",sans-serif;margin:40px;max-width:640px}
h1{color:#1a5276}label{display:block;margin:8px 0 2px}
input,select,button{padding:6px;margin:4px 0}button{background:#2874a6;color:#fff;border:0;padding:8px 16px;border-radius:4px;cursor:pointer}
pre{background:#f4f4f4;padding:12px;overflow:auto;border-radius:4px}</style></head>
<body><h1>CAD2GIS FTTH 转换</h1>
<form action="/convert" method="post" enctype="multipart/form-data" target="_blank">
  <label>CAD 文件(DXF 直接转;DWG 需服务器装 ODA File Converter)</label>
  <input type="file" name="file" accept=".dxf,.dwg" required>
  <label>输出格式</label>
  <select name="output_format"><option value="gpkg">gpkg</option><option value="geojson">geojson</option><option value="shapefile">shapefile</option></select>
  <label><input type="checkbox" name="enable_llm" value="true"> 启用本机 Ollama（低置信度样本复核，默认 Qwen3 1.7B）</label>
  <p><button type="submit">开始转换</button></p>
</form><p><small>也可 <code>POST /convert</code> 传 <code>input_path</code>(服务器本地路径)替代上传。</small></p>
</body></html>"""


@app.get("/health")
def health() -> Dict[str, Any]:
    from cad2gis.engine_identity import engine_identity
    return {
        "engine": engine_identity(),
        "status": "ok",
        "service": "cad2gis",
        "version": app.version,
        "profiles": list(SEMANTIC_PROFILES),
        "output_formats": ["gpkg", "shapefile", "geojson"],
        "llm": {
            "adapter": "ollama",
            "local_only": True,
            "default_model": "qwen3:1.7b",
            "status_endpoint": "/models",
        },
    }


@app.post("/jobs")
async def create_job(
    file: Optional[UploadFile] = File(None),
    input_path: Optional[str] = Form(None),
    output_format: str = Form("gpkg"),
    enable_llm: bool = Form(False),
    llm_model: Optional[str] = Form(None),
    llm_provider: str = Form("ollama"),
    llm_base_url: Optional[str] = Form(None),
    llm_api_key: Optional[str] = Form(None),
    keep_legend: bool = Form(False),
    profile: str = Form("auto"),
    source_epsg: Optional[str] = Form(None),
    target_epsg: Optional[str] = Form(None),
) -> JSONResponse:
    """Create a real background conversion and return its stable task id."""
    if output_format not in ("geojson", "gpkg", "shapefile"):
        raise HTTPException(400, f"output_format 非法: {output_format}")
    semantic_profile = _semantic_profile_path(profile)
    parsed_source_epsg = _parse_optional_epsg(source_epsg, "source_epsg")
    parsed_target_epsg = _parse_optional_epsg(target_epsg, "target_epsg")

    if file is not None and file.filename:
        suffix = Path(file.filename).suffix.lower()
        if suffix not in (".dxf", ".dwg"):
            raise HTTPException(400, f"仅支持 .dxf/.dwg,收到 {suffix}")
        stem = Path(file.filename).stem
        job_id = _new_job_id(stem)
        real_input = str(_upload_path(job_id, file.filename))
        os.makedirs(os.path.dirname(real_input), exist_ok=True)
        with open(real_input, "wb") as target:
            while chunk := await file.read(1024 * 1024):
                target.write(chunk)
        input_name = file.filename
    elif input_path:
        if not os.path.isfile(input_path):
            raise HTTPException(400, f"input_path 不存在: {input_path}")
        stem = Path(input_path).stem
        job_id = _new_job_id(stem)
        real_input = str(Path(input_path).resolve())
        input_name = Path(input_path).name
    else:
        raise HTTPException(400, "需提供 file(上传)或 input_path(本地路径)")

    created_at = _utc_now()
    with _JOBS_LOCK:
        _JOBS[job_id] = {
            "job_id": job_id,
            "status": "queued",
            "stage": "等待转换引擎",
            "progress": 0,
            "message": "源文件已接收",
            "logs": [{"at": created_at, "message": "源文件已接收，任务已创建"}],
            "input_name": input_name,
            "output_format": output_format,
            "enable_llm": enable_llm,
            "llm_model": llm_model,
            "llm_provider": llm_provider,
            "keep_legend": keep_legend,
            "profile": profile,
            "source_epsg": parsed_source_epsg,
            "target_epsg": parsed_target_epsg,
            "created_at": created_at,
            "updated_at": created_at,
        }
    threading.Thread(
        target=_execute_job,
        args=(
            job_id,
            real_input,
            output_format,
            enable_llm,
            keep_legend,
            semantic_profile,
            parsed_source_epsg,
            parsed_target_epsg,
            llm_model, llm_provider, llm_base_url, llm_api_key,
        ),
        name=f"cad2gis-{job_id}",
        daemon=True,
    ).start()
    return JSONResponse(status_code=202, content=_job_snapshot(job_id))


@app.get("/jobs/{job_id}")
def get_job(job_id: str) -> JSONResponse:
    """Return real pipeline state, progress messages and result when complete."""
    return JSONResponse(content=_job_snapshot(job_id))


@app.post("/convert")
async def convert(
    file: Optional[UploadFile] = File(None),
    input_path: Optional[str] = Form(None),
    output_format: str = Form("gpkg"),
    enable_llm: bool = Form(False),
    llm_model: Optional[str] = Form(None),
    llm_provider: str = Form("ollama"),
    llm_base_url: Optional[str] = Form(None),
    llm_api_key: Optional[str] = Form(None),
    keep_legend: bool = Form(False),
    profile: str = Form("auto"),
    source_epsg: Optional[str] = Form(None),
    target_epsg: Optional[str] = Form(None),
) -> JSONResponse:
    """转换 CAD → GIS。

    两种输入二选一:
      - file:multipart 上传(.dxf/.dwg)
      - input_path:服务器本地路径(评委本机有文件时省上传)

    DWG 需服务器装 ODA File Converter(设 ODA_CONVERTER 环境变量);
    DXF 无需外部依赖。
    """
    if output_format not in ("geojson", "gpkg", "shapefile"):
        raise HTTPException(400, f"output_format 非法: {output_format}")
    semantic_profile = _semantic_profile_path(profile)
    parsed_source_epsg = _parse_optional_epsg(source_epsg, "source_epsg")
    parsed_target_epsg = _parse_optional_epsg(target_epsg, "target_epsg")

    tmp_path: Optional[str] = None
    try:
        if file is not None and file.filename:
            # 上传模式:落临时文件
            suffix = Path(file.filename).suffix.lower()
            if suffix not in (".dxf", ".dwg"):
                raise HTTPException(400, f"仅支持 .dxf/.dwg,收到 {suffix}")
            stem = Path(file.filename).stem
            job_id = _new_job_id(stem)
            tmp_path = str(_upload_path(job_id, file.filename))
            os.makedirs(os.path.dirname(tmp_path), exist_ok=True)
            content = await file.read()
            with open(tmp_path, "wb") as f:
                f.write(content)
            real_input = tmp_path
        elif input_path:
            # 本地路径模式
            if not os.path.isfile(input_path):
                raise HTTPException(400, f"input_path 不存在: {input_path}")
            stem = Path(input_path).stem
            job_id = _new_job_id(stem)
            real_input = input_path
        else:
            raise HTTPException(400, "需提供 file(上传)或 input_path(本地路径)")

        logger.info("convert job=%s input=%s fmt=%s llm=%s",
                    job_id, real_input, output_format, enable_llm)
        resp = _run_pipeline(
            real_input,
            job_id,
            output_format,
            enable_llm,
            keep_legend=keep_legend,
            semantic_profile=semantic_profile,
            source_epsg=parsed_source_epsg,
            target_epsg=parsed_target_epsg,
            llm_model=llm_model,
            llm_provider=llm_provider, llm_base_url=llm_base_url, llm_api_key=llm_api_key,
        )
        return JSONResponse(content=resp)
    except HTTPException:
        raise
    except Exception as ex:
        logging.exception("转换失败 job=%s", locals().get("job_id", "?"))
        raise HTTPException(500, f"转换失败: {ex}")


@app.get("/files/{job_id}/{filename:path}")
def download_file(job_id: str, filename: str) -> FileResponse:
    """下载产物(gpkg/shp/geojson/报告)。filename 可含子路径(如 shapefile/BOITE.shp)。"""
    # 防目录穿越:job_id/filename 不能含 .. 或绝对路径
    if ".." in job_id or ".." in filename or filename.startswith(("/", "\\")):
        raise HTTPException(400, "非法路径")
    base = OUTPUT_ROOT / job_id
    target = (base / filename).resolve()
    try:
        target.relative_to(base.resolve())
    except ValueError:
        raise HTTPException(400, "非法路径")
    if not target.is_file():
        raise HTTPException(404, f"文件不存在: {filename}")
    return FileResponse(str(target), filename=target.name,
                        content_disposition_type="inline" if target.suffix == ".html" else "attachment")


def _upload_path(job_id, filename):
    # Preserve the source basename while isolating uploads from deliverables.
    name = str(filename).replace("\\", "/").rsplit("/", 1)[-1]
    if any(char in name for char in '<>:"|?*') or any(ord(char) < 32 for char in name):
        raise HTTPException(400, "文件名包含不支持的字符")
    return OUTPUT_ROOT / job_id / "source" / name


def _build_qgis_delivery(payload):
    """Use the same native QGIS project builder as the plugin, when installed."""
    out = Path(payload["output_dir"])
    gpkg = next((out / name for name in payload["output_files"]
                 if name.startswith("gpkg/") and name.endswith(".gpkg")), None)
    from cad2gis.runtime_paths import find_qgis_python
    try:
        python = str(find_qgis_python())
    except FileNotFoundError:
        python = None
    if gpkg is None or python is None:
        payload["qgis_build"] = {"status": "unavailable", "reason": "QGIS runtime or GPKG unavailable"}
        return
    env = os.environ.copy()
    env["QT_QPA_PLATFORM"] = "offscreen"
    env["PYTHONIOENCODING"] = "utf-8"
    try:
        result = subprocess.run([python, str(_PROJECT_ROOT / "scripts/build_qgis_project.py"),
            str(gpkg), str(out / "Shape/FiberWeave.qgz"), "--shape-dir", str(out / "Shape"),
            "--basemap", "off", "--profile", str(payload.get("stats", {}).get("drawing_profile", "generic"))],
            env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    except (OSError, subprocess.TimeoutExpired) as ex:
        payload["qgis_build"] = {"status": "failed", "message": str(ex)}
        return
    payload["qgis_build"] = {"status": "completed" if result.returncode == 0 else "failed",
        "message": (result.stdout + result.stderr)[-2000:]}


@app.get("/models")
def local_models():
    from cad2gis.local_models import model_status
    return model_status()


@app.get("/models/api/config")
def api_model_config():
    from cad2gis.api_models import public_settings
    return public_settings()


@app.post("/models/api/list")
def api_model_list(base_url: Optional[str] = Form(None), api_key: Optional[str] = Form(None)):
    from cad2gis.api_models import list_models
    try:
        return {"models": list_models(base_url, api_key)}
    except ValueError as ex:
        raise HTTPException(400, str(ex)) from None


@app.post("/models/api/test")
def api_model_test(model: str = Form(...), base_url: Optional[str] = Form(None), api_key: Optional[str] = Form(None)):
    from cad2gis.api_models import test_model
    try:
        return test_model(model, base_url, api_key)
    except ValueError as ex:
        raise HTTPException(400, str(ex)) from None


@app.post("/inspect")
async def inspect_input(file: Optional[UploadFile] = File(None), input_path: Optional[str] = Form(None)):
    from cad2gis.intake import inspect_drawing
    if input_path:
        try:
            return await asyncio.to_thread(inspect_drawing, input_path)
        except ValueError as ex:
            raise HTTPException(400, str(ex)) from ex
    if file is None or Path(file.filename or "").suffix.lower() not in {".dwg", ".dxf"}:
        raise HTTPException(400, "需要 DWG/DXF 文件或本机路径")
    with tempfile.TemporaryDirectory(prefix="tracenet_intake_") as folder:
        path = Path(folder) / ("input" + Path(file.filename).suffix.lower())
        with path.open("wb") as dest:
            while chunk := await file.read(1024 * 1024):
                dest.write(chunk)
        return await asyncio.to_thread(inspect_drawing, str(path))


@app.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: str):
    with _JOBS_LOCK:
        job = _job_snapshot(job_id)
        if job["status"] == "queued":
            _set_job(job_id, cancel_requested=True, status="cancelled",
                     stage="转换已取消", message="排队任务已取消，未启动转换",
                     completed_at=_utc_now())
        elif job["status"] == "running":
            _set_job(job_id, cancel_requested=True, message="正在取消，将在当前处理阶段结束后停止")
        return _job_snapshot(job_id)


@app.get("/jobs/{job_id}/bundle")
def bundle(job_id: str):
    if _job_snapshot(job_id)["status"] != "completed":
        raise HTTPException(409, "任务尚未完成")
    base = OUTPUT_ROOT / job_id
    # Build a fresh snapshot so subsequently imported human reviews are included.
    # Keep the archive outside the delivery tree to prevent recursive ZIP nesting.
    from starlette.background import BackgroundTask
    with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as temporary:
        target = Path(temporary.name)
    try:
        with _JOBS_LOCK, zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(base.rglob("*")):
                if path.is_file() and path.name != "FiberWeave-delivery.zip" and not path.name.startswith("input.") and path.relative_to(base).parts[0] != "source":
                    archive.write(path, path.relative_to(base))
    except Exception:
        target.unlink(missing_ok=True)
        raise
    return FileResponse(target, filename="FiberWeave-delivery.zip",
                        background=BackgroundTask(target.unlink, missing_ok=True))


@app.post("/jobs/{job_id}/evaluate")
async def evaluate(job_id: str, file: UploadFile = File(...)):
    from cad2gis.review_workbench import evaluate_labels
    if _job_snapshot(job_id)["status"] != "completed":
        raise HTTPException(409, "任务尚未完成")
    folder = OUTPUT_ROOT / job_id / "audit"
    try:
        labels = json.loads(await file.read())
        manifest = json.loads((folder / "review_manifest.json").read_text(encoding="utf-8"))
        result = evaluate_labels(manifest, labels)
        token = uuid.uuid4().hex[:8]
        (folder / f"human_labels_{token}.json").write_text(json.dumps(labels, ensure_ascii=False), encoding="utf-8")
        (folder / f"evaluation_{token}.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        return result
    except (ValueError, KeyError) as ex:
        raise HTTPException(400, str(ex)) from ex


class DesktopApp:
    """Serve the built offline SPA and the API on one loopback port."""
    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            path = scope["path"]
            if path.startswith("/api/"):
                scope = dict(scope, path=path[4:], raw_path=path[4:].encode())
            elif path.startswith(("/assets/", "/media/", "/process/", "/result/")) or path == "/":
                dist = _PROJECT_ROOT.parent / "web/dist"
                target = (dist / path.lstrip("/")).resolve()
                if not target.is_relative_to(dist.resolve()):
                    from starlette.responses import Response
                    return await Response(status_code=400)(scope, receive, send)
                if not target.is_file():
                    target = dist / "index.html"
                if target.is_file():
                    response = FileResponse(target, headers={
                        "Cache-Control": "public, max-age=31536000, immutable" if path.startswith("/assets/") else "no-cache",
                    })
                    if target.suffix in {".js", ".css", ".html"}:
                        from starlette.middleware.gzip import GZipMiddleware
                        return await GZipMiddleware(response, minimum_size=1000, compresslevel=5)(scope, receive, send)
                    return await response(scope, receive, send)
        return await app(scope, receive, send)


desktop_app = DesktopApp()


def main() -> int:
    """python -m services.conversion_api 入口。"""
    import uvicorn
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
                        datefmt="%H:%M:%S")
    port = int(os.environ.get("CAD2GIS_PORT", "8000"))
    uvicorn.run("services.conversion_api:desktop_app", host="127.0.0.1", port=port, reload=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
