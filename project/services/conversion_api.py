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
import hashlib
import logging
import os
import re
import sys
import threading
import asyncio
import io
import zipfile
import subprocess
import tempfile
import time
import uuid
import stat
from collections.abc import Mapping, Sequence
from contextlib import asynccontextmanager, contextmanager
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Optional

from fastapi import Body, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel, ConfigDict

# 允许 `python services/conversion_api.py` 直接跑(把项目根加进 sys.path)
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from cad2gis.application import ConversionRequest, convert as convert_use_case  # noqa: E402
from cad2gis.version import __version__  # noqa: E402
from cad2gis import local_models as local_model_runtime  # noqa: E402
from cad2gis import managed_agent, api_models, deliverable_gallery  # noqa: E402
from services import gallery_api  # noqa: E402
from services import delivery_review_api  # noqa: E402
from services import backend_lifecycle  # noqa: E402
from cad2gis.ai_design import (  # noqa: E402
    AiDesignService,
    AiGuardrailError,
    AiPlanner,
    AiPlanningError,
    load_planner_config,
)
from cad2gis.context import PipelineCancelled  # noqa: E402
from cad2gis.design import (  # noqa: E402
    DesignVersionError,
    DesignWorkspace,
    DesignWorkspaceError,
    QgisReviewRequest,
    ReviewError,
)
from cad2gis.design.locking import (  # noqa: E402
    InterprocessLockError,
    interprocess_lock,
)
from cad2gis.review import (  # noqa: E402
    GroundTruthError,
    PushPkAdapterError,
    ReviewEngine,
    ReviewWorkspace,
    ReviewWorkspaceError,
    load_pushpk_dataset,
    load_rule_catalog,
)
from cad2gis.review.adapter import ReviewAdapterError  # noqa: E402
from cad2gis.review.catalog import ReviewCatalogError  # noqa: E402
from cad2gis.review.ground_truth import evaluate_ground_truth  # noqa: E402
from cad2gis.review.metrics import calculate_review_metrics  # noqa: E402
from cad2gis.review.writers import (  # noqa: E402
    verify_and_load_review,
    write_review_artifacts,
)
from cad2gis.runtime_status import collect_runtime_status  # noqa: E402
from cad2gis.utils import dump_json  # noqa: E402
from cad2gis.fibre_topology.assembler import assemble_topology  # noqa: E402
from cad2gis.fibre_topology.package import (  # noqa: E402
    TopologyPackageError,
    load_topology_package,
    write_topology_package,
)
from cad2gis.fibre_topology.quality import validate_topology  # noqa: E402
from cad2gis.fibre_topology.query import FibreTopologyQuery  # noqa: E402
from cad2gis.fibre_topology.sources import SourcePaths, parse_source_bundle  # noqa: E402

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

# Capture loaded code once. Reading disk on each health request would conceal a
# stale Python process after updating the website or backend files in place.
_BACKEND_FILES = (Path(__file__), Path(managed_agent.__file__), Path(api_models.__file__),
                  Path(gallery_api.__file__), Path(deliverable_gallery.__file__),
                  Path(backend_lifecycle.__file__), Path(delivery_review_api.__file__))
_BACKEND_REVISION = hashlib.sha256(':'.join(
    hashlib.sha256(path.read_bytes()).hexdigest() for path in _BACKEND_FILES
).encode('ascii')).hexdigest()
_PIPELINE_LOCK = threading.Lock()

_AI_PLANNER_CONFIG = _PROJECT_ROOT / "config" / "ai_design" / "planner.yaml"
_PUSHPK_ID = re.compile(r"^PPK-[A-F0-9]{20}$")
_PUSHPK_ARCHIVE_LIMIT = 256 * 1024 * 1024
TOPOLOGY_INPUT_FILE_LIMIT = 256 * 1024 * 1024
TOPOLOGY_ARCHIVE_EXPANDED_LIMIT = 1024 * 1024 * 1024
TOPOLOGY_ARCHIVE_MEMBER_LIMIT = 10_000
_PUSHPK_FILE_LIMIT = 256 * 1024 * 1024
_PUSHPK_TOTAL_LIMIT = 1024 * 1024 * 1024
_PUSHPK_ENTRY_LIMIT = 1024
_PUSHPK_RATIO_LIMIT = 200
_GROUND_TRUTH_LIMIT = 4 * 1024 * 1024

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

@asynccontextmanager
async def _host_lifespan(_app):
    from services.host_performance import enable_interactive_performance
    enable_interactive_performance()
    yield


_WEB_MANIFEST = _PROJECT_ROOT.parent / "web" / "package.json"
_WEB_VERSION = (
    json.loads(_WEB_MANIFEST.read_text(encoding="utf-8"))["version"]
    if _WEB_MANIFEST.is_file()
    else __version__
)

app = FastAPI(
    title="CAD2GIS 转换服务",
    description="电信工程 CAD(DWG/DXF)→ GIS 智能转换,FTTH 光纤到户。",
    version=_WEB_VERSION,
    lifespan=_host_lifespan,
)
app.include_router(gallery_api.router)
_BACKEND_LIFECYCLE = backend_lifecycle.BackendLifecycle()
app.add_middleware(backend_lifecycle.LifecycleMiddleware, state=_BACKEND_LIFECYCLE)


@app.exception_handler(RequestValidationError)
async def _request_validation_error(
    request: Request, exc: RequestValidationError
):
    parts = [part for part in request.url.path.split("/") if part]
    if len(parts) >= 3 and parts[0] == "jobs" and parts[2] == "design":
        issues = [
            {
                "location": list(item.get("loc", ())),
                "type": str(item.get("type", "validation_error")),
            }
            for item in exc.errors()
        ]
        return JSONResponse(
            status_code=400,
            content={
                "detail": {
                    "code": "REQUEST_JSON_INVALID",
                    "message": "请求体不是有效的 JSON",
                    "context": {"issues": issues},
                }
            },
        )
    return await request_validation_exception_handler(request, exc)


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
    if enable_llm and llm_provider == 'server':
        connection = managed_agent.conversion_settings()
        llm_provider, llm_base_url, llm_api_key, llm_model = (
            connection[name] for name in ('llm_provider', 'llm_base_url', 'llm_api_key', 'llm_model'))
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


def _completed_job_directory(job_id: str) -> Path:
    if (
        not isinstance(job_id, str)
        or not job_id.strip()
        or job_id in {".", ".."}
        or Path(job_id).name != job_id
    ):
        raise HTTPException(400, "非法任务 ID")
    job = _job_snapshot(job_id)
    if job.get("status") != "completed":
        raise HTTPException(409, "任务尚未完成，不能启动智能设计")
    output_root = OUTPUT_ROOT.resolve()
    unresolved = OUTPUT_ROOT / job_id
    if unresolved.is_symlink():
        raise HTTPException(400, "任务目录不能是符号链接")
    try:
        directory = unresolved.resolve(strict=True)
        directory.relative_to(output_root)
    except (OSError, ValueError) as exc:
        raise HTTPException(404, f"任务产物目录不存在: {job_id}") from exc
    if os.path.normcase(str(unresolved.absolute())) != os.path.normcase(str(directory)):
        raise HTTPException(400, "任务目录不能经过符号链接或目录联接")
    if not directory.is_dir():
        raise HTTPException(404, f"任务产物目录不存在: {job_id}")
    return directory


app.include_router(delivery_review_api.create_delivery_review_router(
    OUTPUT_ROOT, _PROJECT_ROOT, job_resolver=_completed_job_directory))


def _same_filesystem_path(first: Path, second: Path) -> bool:
    return os.path.normcase(str(first)) == os.path.normcase(str(second))


def _assert_design_tree_safe(job_directory: Path, *, create: bool) -> Path:
    design_directory = job_directory / "design"
    prospective = design_directory.resolve(strict=False)
    if not _same_filesystem_path(design_directory.absolute(), prospective):
        raise HTTPException(400, "design 目录不能经过符号链接或目录联接")
    if not design_directory.exists() and not design_directory.is_symlink():
        if not create:
            return design_directory
        design_directory.mkdir()
    try:
        resolved_design = design_directory.resolve(strict=True)
        resolved_design.relative_to(job_directory)
    except (OSError, ValueError) as exc:
        raise HTTPException(400, "design 目录不安全") from exc
    if (
        design_directory.is_symlink()
        or not design_directory.is_dir()
        or not _same_filesystem_path(design_directory.absolute(), resolved_design)
    ):
        raise HTTPException(400, "design 目录不能经过符号链接或目录联接")
    pending = [design_directory]
    while pending:
        parent = pending.pop()
        try:
            entries = list(os.scandir(parent))
        except OSError as exc:
            raise HTTPException(400, "design 目录无法安全读取") from exc
        for entry in entries:
            path = Path(entry.path)
            try:
                resolved = path.resolve(strict=True)
                resolved.relative_to(resolved_design)
            except (OSError, ValueError) as exc:
                raise HTTPException(400, "design 子目录越过任务边界") from exc
            if entry.is_symlink() or not _same_filesystem_path(path.absolute(), resolved):
                raise HTTPException(400, "design 子目录含符号链接或目录联接")
            if entry.is_dir(follow_symlinks=False):
                pending.append(path)
            elif not entry.is_file(follow_symlinks=False):
                raise HTTPException(400, "design 目录含不支持的文件类型")
    return design_directory


def _design_workspace(
    job_id: str,
    *,
    create_design: bool = False,
    require_started: bool = False,
) -> DesignWorkspace:
    job_directory = _completed_job_directory(job_id)
    design_directory = _assert_design_tree_safe(
        job_directory, create=create_design
    )
    if require_started and not (design_directory / "gap_inventory.json").is_file():
        raise DesignWorkspaceError(
            "GAP_INVENTORY_NOT_FOUND", "run engineering-gap analysis first"
        )
    return DesignWorkspace.open(job_directory)


def _assert_review_tree_safe(job_directory: Path, *, create: bool) -> Path:
    review_directory = job_directory / "review"
    prospective = review_directory.resolve(strict=False)
    if not _same_filesystem_path(review_directory.absolute(), prospective):
        raise HTTPException(400, "review 目录不能经过符号链接或目录联接")
    if not review_directory.exists() and not review_directory.is_symlink():
        if not create:
            return review_directory
        review_directory.mkdir()
    try:
        resolved_review = review_directory.resolve(strict=True)
        resolved_review.relative_to(job_directory)
    except (OSError, ValueError) as exc:
        raise HTTPException(400, "review 目录不安全") from exc
    if (
        review_directory.is_symlink()
        or not review_directory.is_dir()
        or not _same_filesystem_path(review_directory.absolute(), resolved_review)
    ):
        raise HTTPException(400, "review 目录不能经过符号链接或目录联接")
    pending = [review_directory]
    while pending:
        parent = pending.pop()
        try:
            entries = list(os.scandir(parent))
        except OSError as exc:
            raise HTTPException(400, "review 目录无法安全读取") from exc
        for entry in entries:
            path = Path(entry.path)
            try:
                resolved = path.resolve(strict=True)
                resolved.relative_to(resolved_review)
            except (OSError, ValueError) as exc:
                raise HTTPException(400, "review 子目录越过任务边界") from exc
            if entry.is_symlink() or not _same_filesystem_path(path.absolute(), resolved):
                raise HTTPException(400, "review 子目录含符号链接或目录联接")
            if entry.is_dir(follow_symlinks=False):
                pending.append(path)
            elif not entry.is_file(follow_symlinks=False):
                raise HTTPException(400, "review 目录含不支持的文件类型")
    return review_directory


def _review_workspace(job_id: str, *, create_review: bool) -> ReviewWorkspace:
    job_directory = _completed_job_directory(job_id)
    _assert_review_tree_safe(job_directory, create=create_review)
    profile = str(_job_snapshot(job_id).get("profile", "auto")).strip().lower()
    return ReviewWorkspace.open(
        job_directory,
        profile_name=profile if profile in {"morocco", "indonesia"} else None,
    )


@contextmanager
def _design_operation_lock(job_id: str):
    resource = OUTPUT_ROOT / str(job_id) / "design-workspace"
    try:
        with interprocess_lock(resource, timeout_seconds=30.0):
            yield
    except InterprocessLockError as exc:
        raise DesignWorkspaceError(
            "DESIGN_LOCK_TIMEOUT", "another design operation is still running"
        ) from exc


@contextmanager
def _review_operation_lock(job_id: str):
    resource = OUTPUT_ROOT / str(job_id) / "review-workspace"
    try:
        with interprocess_lock(resource, timeout_seconds=30.0):
            yield
    except InterprocessLockError as exc:
        raise ReviewWorkspaceError("REVIEW_LOCK_TIMEOUT") from exc


@contextmanager
def _topology_operation_lock(job_id: str):
    resource = OUTPUT_ROOT / str(job_id) / "topology-workspace"
    try:
        with interprocess_lock(resource, timeout_seconds=30.0):
            yield
    except InterprocessLockError as exc:
        raise TopologyPackageError("TOPOLOGY_LOCK_TIMEOUT") from exc


class TopologyBuildRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _topology_input_error(code: str, *, status_code: int = 400) -> HTTPException:
    return HTTPException(
        status_code,
        detail={
            "code": code,
            "message": "光纤拓扑输入无效",
            "context": {},
        },
    )


async def _read_topology_upload(upload: UploadFile) -> tuple[str, bytes]:
    filename = str(upload.filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    if not filename or any(char in filename for char in '<>:"|?*'):
        raise _topology_input_error("TOPOLOGY_INPUT_FILENAME_INVALID")
    payload = await upload.read(TOPOLOGY_INPUT_FILE_LIMIT + 1)
    if len(payload) > TOPOLOGY_INPUT_FILE_LIMIT:
        raise _topology_input_error("TOPOLOGY_INPUT_TOO_LARGE", status_code=413)
    if not payload:
        raise _topology_input_error("TOPOLOGY_INPUT_EMPTY")
    return filename, payload


def _validate_topology_workbook(filename: str, payload: bytes) -> None:
    if Path(filename).suffix.casefold() != ".xlsx":
        raise _topology_input_error("TOPOLOGY_INPUT_TYPE_INVALID")
    try:
        from openpyxl import load_workbook

        workbook = load_workbook(io.BytesIO(payload), read_only=True, data_only=True)
        if not workbook.sheetnames:
            raise ValueError("empty workbook")
        workbook.close()
    except Exception as exc:
        raise _topology_input_error("TOPOLOGY_WORKBOOK_INVALID") from exc


def _validated_topology_archive(payload: bytes) -> tuple[tuple[str, bytes], ...]:
    try:
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            infos = [item for item in archive.infolist() if not item.is_dir()]
            if len(infos) > TOPOLOGY_ARCHIVE_MEMBER_LIMIT:
                raise _topology_input_error("TOPOLOGY_ARCHIVE_TOO_MANY_FILES")
            if sum(item.file_size for item in infos) > TOPOLOGY_ARCHIVE_EXPANDED_LIMIT:
                raise _topology_input_error(
                    "TOPOLOGY_ARCHIVE_TOO_LARGE", status_code=413
                )
            members = []
            for info in infos:
                normalized = info.filename.replace("\\", "/")
                relative = PurePosixPath(normalized)
                if (
                    not normalized
                    or relative.is_absolute()
                    or ".." in relative.parts
                    or ":" in relative.parts[0]
                ):
                    raise _topology_input_error("TOPOLOGY_ARCHIVE_UNSAFE")
                members.append((relative.as_posix(), archive.read(info)))
    except HTTPException:
        raise
    except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
        raise _topology_input_error("TOPOLOGY_ARCHIVE_INVALID") from exc
    if not any(PurePosixPath(name).name.casefold() == "cable.shp" for name, _ in members):
        raise _topology_input_error("TOPOLOGY_GIS_CABLE_LAYER_MISSING")
    return tuple(members)


def _write_topology_project(
    *,
    project_code: str,
    uploads: Mapping[str, tuple[str, bytes]],
    gis_members: Sequence[tuple[str, bytes]] | None,
) -> dict[str, Any]:
    # Archives commonly wrap the SHP family in Shape/ or a project directory.
    # Resolve a unique dataset, preserving every sidecar and its source path.
    gis_target = PurePosixPath('.')
    if gis_members is not None:
        candidates = []
        for name, _ in gis_members:
            member = PurePosixPath(name)
            if member.name.casefold() == 'cable.shp':
                candidates.append(member.parent)
            elif member.suffix.casefold() == '.gpkg':
                candidates.append(member)
        if len(candidates) > 1:
            raise _topology_input_error('TOPOLOGY_GIS_AMBIGUOUS')
        if candidates:
            gis_target = candidates[0]
    OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)
    job_id = _new_job_id(project_code)
    job_directory = OUTPUT_ROOT / job_id
    inputs_directory = job_directory / "inputs"
    inputs_directory.mkdir(parents=True)
    manifest: dict[str, str] = {"project_code": project_code}

    gis_filename, gis_payload = uploads["gis"]
    if gis_members is not None:
        gis_directory = inputs_directory / "gis"
        for relative_name, content in gis_members:
            target = gis_directory.joinpath(*PurePosixPath(relative_name).parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        manifest["gis_path"] = (gis_directory / gis_target).relative_to(job_directory).as_posix()
    else:
        target = inputs_directory / "gis" / gis_filename
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(gis_payload)
        manifest["gis_path"] = target.relative_to(job_directory).as_posix()

    for role in ("routes_optiques", "plans_de_boite", "plan_de_baie", "synoptique"):
        filename, payload = uploads[role]
        target = inputs_directory / role / filename
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
        manifest[role] = target.relative_to(job_directory).as_posix()
    (job_directory / "topology_inputs.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    now = _utc_now()
    job = {
        "job_id": job_id,
        "status": "completed",
        "task_type": "fibre_topology",
        "stage": "拓扑资料已登记",
        "progress": 100,
        "message": "资料预检通过，可以构建光纤拓扑",
        "topology_status": "REGISTERED",
        "project_code": project_code,
        "input_name": project_code,
        "created_at": now,
        "updated_at": now,
        "logs": [{"at": now, "message": "五类拓扑资料已安全登记"}],
    }
    (job_directory / "job.json").write_text(
        json.dumps(job, ensure_ascii=False), encoding="utf-8"
    )
    with _JOBS_LOCK:
        _JOBS[job_id] = job
    return _job_snapshot(job_id)


def _topology_http_exception(exc: Exception) -> HTTPException:
    if isinstance(exc, HTTPException):
        return exc
    raw_code = str(exc) or exc.__class__.__name__
    code = raw_code.split(":", 1)[0]
    status_code = 404 if code.endswith(("NOT_FOUND", "MISSING_FILE")) else 400
    if code in {"DESTINATION_EXISTS", "TOPOLOGY_LOCK_TIMEOUT"}:
        status_code = 409
    return HTTPException(
        status_code,
        detail={
            "code": code,
            "message": "光纤拓扑包无法读取或生成",
            "context": {},
        },
    )


def _topology_directory(job_id: str) -> Path:
    job_directory = _completed_job_directory(job_id)
    topology_directory = job_directory / "topology"
    if topology_directory.is_symlink():
        raise HTTPException(400, "topology 目录不能是符号链接")
    try:
        resolved = topology_directory.resolve(strict=True)
        resolved.relative_to(job_directory)
    except FileNotFoundError as exc:
        raise HTTPException(404, "光纤拓扑包尚未生成") from exc
    except (OSError, ValueError) as exc:
        raise HTTPException(400, "topology 目录不安全") from exc
    if not _same_filesystem_path(topology_directory.absolute(), resolved):
        raise HTTPException(400, "topology 目录不能经过符号链接或目录联接")
    return resolved


def _topology_query(job_id: str) -> FibreTopologyQuery:
    try:
        return FibreTopologyQuery(load_topology_package(_topology_directory(job_id)))
    except Exception as exc:
        raise _topology_http_exception(exc) from exc


def _topology_source_paths(job_id: str) -> tuple[SourcePaths, str]:
    job_directory = _completed_job_directory(job_id)
    manifest_path = job_directory / "topology_inputs.json"
    if manifest_path.is_symlink() or not manifest_path.is_file():
        raise TopologyPackageError("TOPOLOGY_INPUTS_NOT_FOUND")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise TopologyPackageError("TOPOLOGY_INPUTS_INVALID") from exc
    required = (
        "gis_path",
        "routes_optiques",
        "plans_de_boite",
        "plan_de_baie",
        "synoptique",
    )
    resolved_paths: dict[str, Path] = {}
    for name in required:
        raw_value = manifest.get(name)
        if not isinstance(raw_value, str) or not raw_value.strip():
            raise TopologyPackageError(f"TOPOLOGY_INPUT_MISSING:{name}")
        relative = Path(raw_value)
        if relative.is_absolute() or ".." in relative.parts:
            raise TopologyPackageError(f"TOPOLOGY_INPUT_UNSAFE:{name}")
        unresolved = job_directory / relative
        if unresolved.is_symlink():
            raise TopologyPackageError(f"TOPOLOGY_INPUT_UNSAFE:{name}")
        try:
            resolved = unresolved.resolve(strict=True)
            resolved.relative_to(job_directory)
        except (OSError, ValueError) as exc:
            raise TopologyPackageError(f"TOPOLOGY_INPUT_UNSAFE:{name}") from exc
        if not _same_filesystem_path(unresolved.absolute(), resolved):
            raise TopologyPackageError(f"TOPOLOGY_INPUT_UNSAFE:{name}")
        resolved_paths[name] = resolved
    project_code = str(manifest.get("project_code", "EJA01-MRJ01")).strip()
    if not project_code:
        raise TopologyPackageError("PROJECT_CODE_MISSING")
    return SourcePaths(**resolved_paths), project_code


def _design_http_exception(exc: Exception) -> HTTPException:
    code = str(getattr(exc, "code", "REVIEW_ERROR"))
    message = str(getattr(exc, "message", str(exc)))
    for root in (OUTPUT_ROOT, _PROJECT_ROOT):
        for value in {str(root.resolve()), root.resolve().as_posix()}:
            message = message.replace(value, "<workspace>")
    context = getattr(exc, "context", {})
    if not isinstance(context, Mapping):
        context = {}
    public_context_keys = {
        "gap_id",
        "status",
        "allowed_actions",
        "scenario_id",
        "candidate_id",
        "expected",
        "actual",
        "before",
        "after",
        "cause",
        "resource_id",
    }
    context = {key: value for key, value in context.items() if key in public_context_keys}
    if code.endswith("_NOT_FOUND"):
        status_code = 404
    elif (
        code.startswith("STALE_")
        or code.endswith(("_CHANGED", "_CONFLICT", "_MISMATCH"))
        or code
        in {
            "VERSION_INVALID",
            "DEPENDENCY_NOT_APPROVED",
            "RESOURCE_BUDGET_EXCEEDED",
            "RESOURCE_BUDGET_INVALID",
            "GAP_INVENTORY_INVALID",
            "GAP_DECISION_JOURNAL_INVALID",
            "SCENARIO_PACKAGE_INVALID",
            "REVIEW_SESSION_INVALID",
            "REVIEW_SOURCE_INVALID",
            "DESIGN_VERSION_INVALID",
            "OUTPUT_ROOT_UNSAFE",
            "VERSION_PUBLISH_FAILED",
            "DESIGN_LOCK_TIMEOUT",
        }
    ):
        status_code = 409
    else:
        status_code = 400
    return HTTPException(
        status_code,
        detail={"code": code, "message": message, "context": dict(context)},
    )


def _review_http_exception(exc: Exception) -> HTTPException:
    raw_code = str(getattr(exc, "code", "") or "")
    message = str(getattr(exc, "message", str(exc)))
    code = raw_code or message.partition(":")[0].strip() or "REVIEW_ERROR"
    for root in (OUTPUT_ROOT, _PROJECT_ROOT):
        for value in {str(root.resolve()), root.resolve().as_posix()}:
            message = message.replace(value, "<workspace>")
    if code in {"REVIEW_NOT_ANALYZED", "REVIEW_FINDING_NOT_FOUND"} or code.endswith("_NOT_FOUND"):
        status_code = 404
    elif code.endswith(("_CONFLICT", "_COLLISION")) or code in {
        "REVIEW_LOCK_TIMEOUT", "REVIEW_RUN_INVALID", "REVIEW_TEMP_EXISTS",
    }:
        status_code = 409
    else:
        status_code = 400
    return HTTPException(
        status_code,
        detail={"code": code, "message": message, "context": {}},
    )


def _model_unavailable(exc: Exception, model: str) -> HTTPException:
    """Return an actionable error without exposing host runtime details."""
    return HTTPException(
        503,
        detail={
            "code": "LOCAL_MODEL_UNAVAILABLE",
            "message": str(exc),
            "context": {
                "model": model,
                "status_endpoint": "/models",
                "remediation": f"ollama pull {model}",
            },
        },
    )


def _ai_http_exception(exc: Exception) -> HTTPException:
    code = str(exc).partition(":")[0].strip() or "AI_PLANNING_FAILED"
    if code in {"AI_RUN_BUNDLE_INVALID", "AI_RUN_NOT_FOUND"}:
        status_code = 404
    elif "REVISION" in code or code.endswith(("_CONFLICT", "_MISMATCH")):
        status_code = 409
    elif isinstance(exc, AiGuardrailError) or code.startswith((
        "AI_CONSTRAINT", "AI_GUARDRAIL", "AI_REFERENCE", "AI_NUMBER"
    )):
        status_code = 422
    elif code in {"AI_KNOWLEDGE_INDEX_NOT_AVAILABLE", "AI_STANDARD_EVIDENCE_NOT_FOUND"}:
        status_code = 503
    else:
        status_code = 400
    return HTTPException(
        status_code,
        detail={"code": code, "message": str(exc), "context": {}},
    )


def _installed_model(model: str) -> dict[str, Any]:
    try:
        state = local_model_runtime.require_model(model)
    except ValueError as exc:
        raise _model_unavailable(exc, model) from exc
    return next(
        (
            item for item in state.get("models", ())
            if item.get("id") == model and item.get("installed")
        ),
        {"id": model, "digest": "MODEL_DIGEST_NOT_AVAILABLE"},
    )


def _ai_planner(model: str, *, model_digest: str | None = None) -> AiPlanner:
    # A persisted run's provenance wins over a potentially overlapping model name.
    online = (model_digest.startswith('service:') if model_digest is not None
              else model == 'server' or model == managed_agent.status().get('model'))
    if online:
        try:
            client = managed_agent.client()
        except ValueError as exc:
            raise HTTPException(503, detail={'code': 'AGENT_UNAVAILABLE', 'message': str(exc)}) from exc
        config = load_planner_config(_AI_PLANNER_CONFIG)
        config.update(model=client.model, model_digest=client.model_digest)
        return AiPlanner(model_client=client, config=config)
    installed = _installed_model(model)
    config = load_planner_config(_AI_PLANNER_CONFIG)
    config["model"] = model
    config["model_digest"] = str(
        installed.get("digest") or "MODEL_DIGEST_NOT_AVAILABLE"
    )
    return AiPlanner(config=config)


class _FeedbackPlanner:
    def __init__(self, planner: AiPlanner, feedback: Mapping[str, Any]) -> None:
        self.planner = planner
        self.feedback = dict(feedback)

    def standard_chunks_for(self, workspace, selected_gap_ids):
        return self.planner.standard_chunks_for(workspace, selected_gap_ids)

    def plan(self, packet):
        return self.planner.plan_with_feedback(packet, self.feedback)

    def revise(self, run, feedback):
        return self.planner.revise(run, feedback)


def _ai_run_response(workspace: DesignWorkspace, run_id: str) -> dict[str, Any]:
    service = AiDesignService.open(workspace)
    manifest = service.summary(run_id)
    relative = Path("design") / "ai" / "runs" / run_id
    root = workspace.root / relative
    payload = {
        **manifest,
        "evidence_packet": json.loads(
            (root / "evidence_packet.json").read_text(encoding="utf-8")
        ),
        "retrieved_standards": json.loads(
            (root / "retrieved_standards.json").read_text(encoding="utf-8")
        ),
        "model_responses": json.loads(
            (root / "model_responses.json").read_text(encoding="utf-8")
        ),
        "design_intents": json.loads(
            (root / "design_intents.json").read_text(encoding="utf-8")
        ),
        "constraint_feedback": json.loads(
            (root / "constraint_feedback.json").read_text(encoding="utf-8")
        ),
        "artifacts": {
            name.removesuffix(".json"): (relative / name).as_posix()
            for name in (
                "ai_run_manifest.json",
                "evidence_packet.json",
                "retrieved_standards.json",
                "model_responses.json",
                "design_intents.json",
                "constraint_feedback.json",
            )
        },
    }
    return _public_runtime_value(payload)


class _InsightRetriever:
    def __init__(self, index_path: Path, enabled: bool = True) -> None:
        self.index_path = index_path
        self.enabled = enabled

    def retrieve_for_finding(self, finding, profile):
        if not self.enabled or not self.index_path.is_file():
            return ()
        from cad2gis.knowledge.retriever import retrieve

        object_types = [finding.layer] if finding.layer else ["CABLE"]
        queries = (
            f"{finding.summary} {finding.remediation}",
            "光缆 接入" if finding.layer in {"IMB", "BOITE"} else "线路 光缆",
        )
        for query in queries:
            chunks = retrieve(
                self.index_path,
                query,
                profile=profile,
                object_types=object_types,
                rule_ids=[finding.rule_id],
                limit=3,
            )
            if chunks:
                return chunks
        return ()


class _InsightModel:
    def __init__(self, model: str, model_digest: str) -> None:
        self.model = model
        self.model_digest = model_digest
        self.cache_path = str(Path(os.environ.get("LOCALAPPDATA", str(Path.home() / ".cache")))
                              / "FiberWeave" / "review_insights.sqlite3")

    def chat_json(self, *args, **kwargs):
        return local_model_runtime.chat_json(*args, **kwargs)


def _insight_dependencies(model: str):
    online = model == 'server' or model == managed_agent.status().get('model')
    if online:
        try:
            client = managed_agent.client()
        except ValueError as exc:
            raise HTTPException(503, detail={'code': 'AGENT_UNAVAILABLE', 'message': str(exc)}) from exc
    installed = {} if online else _installed_model(model)
    config = load_planner_config(_AI_PLANNER_CONFIG)
    index = Path(str(config.get("knowledge_index_path") or ""))
    if config.get("enable_standard_references", False) and not index.is_file():
        raise HTTPException(
            503,
            detail={
                "code": "AI_KNOWLEDGE_INDEX_NOT_AVAILABLE",
                "message": "规范知识索引尚未构建",
                "context": {},
            },
        )
    return (
        _InsightRetriever(index, enabled=config.get("enable_standard_references", False)),
        client if online else _InsightModel(
            model, str(installed.get("digest") or "MODEL_DIGEST_NOT_AVAILABLE")
        ),
    )


def _pushpk_base() -> Path:
    root = OUTPUT_ROOT / "_pushpk"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _pushpk_job_root(pushpk_job_id: str) -> Path:
    if not _PUSHPK_ID.fullmatch(str(pushpk_job_id)):
        raise HTTPException(400, "非法 PushPK 任务 ID")
    base = _pushpk_base().resolve()
    root = base / pushpk_job_id
    if root.is_symlink() or not root.is_dir():
        raise HTTPException(404, f"PushPK 任务不存在: {pushpk_job_id}")
    resolved = root.resolve(strict=True)
    try:
        resolved.relative_to(base)
    except ValueError as exc:
        raise HTTPException(400, "PushPK 任务目录不安全") from exc
    if not _same_filesystem_path(root.absolute(), resolved):
        raise HTTPException(400, "PushPK 任务目录不能经过链接")
    return root


def _zip_member_path(name: str) -> PurePosixPath:
    normalized = str(name).replace("\\", "/")
    path = PurePosixPath(normalized)
    if (
        not normalized
        or "\x00" in normalized
        or path.is_absolute()
        or ".." in path.parts
        or _WINDOWS_ABSOLUTE_PATH.match(normalized)
    ):
        raise HTTPException(400, "ZIP 包含越界路径")
    return path


def _validate_zip(archive: zipfile.ZipFile) -> tuple[list[zipfile.ZipInfo], int]:
    entries = archive.infolist()
    files = [item for item in entries if not item.is_dir()]
    if not files or len(files) > _PUSHPK_ENTRY_LIMIT:
        raise HTTPException(400, "ZIP 文件数量为空或超过限制")
    names: set[str] = set()
    total = 0
    for entry in entries:
        path = _zip_member_path(entry.filename)
        key = path.as_posix().casefold().rstrip("/")
        if key in names:
            raise HTTPException(400, "ZIP 包含重复文件名")
        names.add(key)
        file_type = (entry.external_attr >> 16) & 0o170000
        if file_type == stat.S_IFLNK:
            raise HTTPException(400, "ZIP 不允许符号链接")
        if entry.flag_bits & 0x1:
            raise HTTPException(400, "ZIP 不允许加密条目")
        if entry.file_size > _PUSHPK_FILE_LIMIT:
            raise HTTPException(400, "ZIP 单文件超过限制")
        total += entry.file_size
        if total > _PUSHPK_TOTAL_LIMIT:
            raise HTTPException(400, "ZIP 解压总大小超过限制")
        ratio = entry.file_size / max(entry.compress_size, 1)
        if entry.file_size > 1024 * 1024 and ratio > _PUSHPK_RATIO_LIMIT:
            raise HTTPException(400, "ZIP 压缩比异常")
    return entries, total


def _extract_zip(archive: zipfile.ZipFile, destination: Path) -> tuple[int, int]:
    entries, total = _validate_zip(archive)
    destination.mkdir(parents=True, exist_ok=False)
    root = destination.resolve(strict=True)
    for entry in entries:
        relative = _zip_member_path(entry.filename)
        target = destination.joinpath(*relative.parts)
        resolved = target.resolve(strict=False)
        try:
            resolved.relative_to(root)
        except ValueError as exc:
            raise HTTPException(400, "ZIP 包含越界路径") from exc
        if entry.is_dir():
            resolved.mkdir(parents=True, exist_ok=True)
            continue
        resolved.parent.mkdir(parents=True, exist_ok=True)
        written = 0
        with archive.open(entry, "r") as source, resolved.open("xb") as output:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                written += len(chunk)
                if written > entry.file_size or written > _PUSHPK_FILE_LIMIT:
                    raise HTTPException(400, "ZIP 条目大小与目录记录不符")
                output.write(chunk)
        if written != entry.file_size:
            raise HTTPException(400, "ZIP 条目不完整")
    return len([item for item in entries if not item.is_dir()]), total


def _design_payload(
    payload: Any,
    *,
    allowed: set[str],
    required: set[str],
) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise HTTPException(400, "请求体必须是 JSON 对象")
    values = dict(payload)
    unknown = sorted(set(values) - allowed)
    missing = sorted(required - set(values))
    if unknown:
        raise HTTPException(400, f"未知字段: {unknown}")
    if missing:
        raise HTTPException(400, f"缺少字段: {missing}")
    return values


def _design_text(payload: Mapping[str, Any], name: str) -> str:
    value = payload.get(name)
    if not isinstance(value, str) or not value.strip():
        raise HTTPException(400, f"{name} 必须是非空字符串")
    return value.strip()


def _design_string_list(
    payload: Mapping[str, Any],
    name: str,
    *,
    allow_empty: bool = False,
) -> list[str]:
    value = payload.get(name)
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise HTTPException(400, f"{name} 必须是字符串数组")
    result = [item.strip() for item in value if isinstance(item, str) and item.strip()]
    if len(result) != len(value) or len(result) != len(set(result)):
        raise HTTPException(400, f"{name} 包含空值、非字符串或重复值")
    if not allow_empty and not result:
        raise HTTPException(400, f"{name} 不能为空")
    return result


def _design_response(
    workspace: DesignWorkspace, **operation_payload: Any
) -> JSONResponse:
    payload = workspace.summary()
    payload.update(operation_payload)
    return JSONResponse(content=_serialize_response(payload))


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
            "preprocess_timings_seconds", "crs_detection", "engine", "semantic_profile", "reviewed_drawing_match", "profile_resolution"}}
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
    """极简上传表单(可直接在浏览器使用)。"""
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
    """Identify the running process separately from the files currently on disk."""
    from cad2gis.engine_identity import engine_identity
    return {
        "engine": engine_identity(),
        "status": "ok",
        "service": "cad2gis",
        "backend_revision": _BACKEND_REVISION,
        "restart_protocol": 1,
        "pid": os.getpid(),
        "draining": _BACKEND_LIFECYCLE.draining,
        "agent_connection_contract": 1,
        "workspace": str(_PROJECT_ROOT.parent.resolve()),
        "version": app.version,
        "profiles": list(SEMANTIC_PROFILES),
        "output_formats": ["gpkg", "shapefile", "geojson"],
        "llm": {
            "adapter": "managed_agent",
            "local_only": False,
            "status_endpoint": "/agent/status",
            "local_runtime": {
                "adapter": "ollama",
                "default_model": os.environ.get("CAD2GIS_LOCAL_MODEL", "qwen3:4b"),
                "status_endpoint": "/models",
            },
        },
    }


@app.post('/runtime/prepare-restart')
def prepare_backend_restart(request: Request, identity: dict = Body(...)):
    # Only the local launcher, never an arbitrary browser origin, may drain.
    if (not request.client or request.client.host not in {'127.0.0.1', '::1'}
            or request.headers.get('origin')
            or request.headers.get('x-fiberweave-launcher') != 'restart'):
        raise HTTPException(403, 'Only the local launcher may restart this backend.')
    if (identity.get('pid') != os.getpid()
            or identity.get('backend_revision') != _BACKEND_REVISION
            or identity.get('workspace') != str(_PROJECT_ROOT.parent.resolve())):
        raise HTTPException(409, 'The backend identity changed; retry startup.')

    def active_jobs():
        with _JOBS_LOCK:
            return any(job.get('status') in {'queued', 'running'} for job in _JOBS.values())

    if not _BACKEND_LIFECYCLE.drain_if_idle(active_jobs):
        raise HTTPException(409, 'Tasks or requests are still running; retry after they finish.')
    return {'ready_to_stop': True, 'pid': os.getpid()}


_PRIVATE_RUNTIME_KEYS = {"api_key", "password", "private_token", "secret", "token"}
_WINDOWS_ABSOLUTE_PATH = re.compile(r"^[A-Za-z]:[\\/]")


def _public_runtime_value(value: Any, *, key: str = "") -> Any:
    """Remove credentials and host-absolute paths from runtime diagnostics."""
    if isinstance(value, Mapping):
        return {
            str(child_key): _public_runtime_value(child_value, key=str(child_key))
            for child_key, child_value in value.items()
            if not str(child_key).startswith("_")
            and str(child_key).lower() not in _PRIVATE_RUNTIME_KEYS
        }
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return [_public_runtime_value(item, key=key) for item in value]
    if isinstance(value, str) and (
        _WINDOWS_ABSOLUTE_PATH.match(value) or value.startswith(("/", "\\\\"))
    ):
        return Path(value.replace("\\", "/")).name
    return value


@app.get("/runtime")
def runtime_status(probe: bool = False) -> JSONResponse:
    model = os.environ.get("CAD2GIS_LOCAL_MODEL", "qwen3:4b")
    status = collect_runtime_status(_PROJECT_ROOT.parent, model=model, probe=probe)
    return JSONResponse(
        content=_public_runtime_value(status),
        headers={"Cache-Control": "public, max-age=5" if not probe else "no-store"},
    )


@app.post("/topology-projects")
async def create_topology_project(
    project_code: str = Form(...),
    gis: UploadFile = File(...),
    routes_optiques: UploadFile = File(...),
    plans_de_boite: UploadFile = File(...),
    plan_de_baie: UploadFile = File(...),
    synoptique: UploadFile = File(...),
) -> JSONResponse:
    """Register five role-specific topology inputs inside one isolated job."""
    normalized_project = project_code.strip()
    if not normalized_project or len(normalized_project) > 128:
        raise _topology_input_error("TOPOLOGY_PROJECT_CODE_INVALID")
    raw_uploads = {
        "gis": gis,
        "routes_optiques": routes_optiques,
        "plans_de_boite": plans_de_boite,
        "plan_de_baie": plan_de_baie,
        "synoptique": synoptique,
    }
    uploads = {
        role: await _read_topology_upload(upload)
        for role, upload in raw_uploads.items()
    }
    filenames = [filename.casefold() for filename, _ in uploads.values()]
    if len(set(filenames)) != len(filenames):
        raise _topology_input_error("TOPOLOGY_DUPLICATE_FILENAME")
    for role in ("routes_optiques", "plans_de_boite", "plan_de_baie", "synoptique"):
        _validate_topology_workbook(*uploads[role])
    gis_filename, gis_payload = uploads["gis"]
    gis_suffix = Path(gis_filename).suffix.casefold()
    if gis_suffix == ".zip":
        gis_members = _validated_topology_archive(gis_payload)
    elif gis_suffix == ".gpkg":
        gis_members = None
    else:
        raise _topology_input_error("TOPOLOGY_INPUT_TYPE_INVALID")
    payload = _write_topology_project(
        project_code=normalized_project,
        uploads=uploads,
        gis_members=gis_members,
    )
    return JSONResponse(status_code=201, content=payload)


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

    # Resolve the request-scoped connection before handing work to a new thread.
    if enable_llm and llm_provider == 'server':
        try:
            connection = managed_agent.conversion_settings()
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        llm_provider, llm_base_url, llm_api_key, llm_model = (
            connection[name] for name in ('llm_provider', 'llm_base_url', 'llm_api_key', 'llm_model'))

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


@app.post("/jobs/{job_id}/topology/build")
def build_fibre_topology(
    job_id: str, _request: TopologyBuildRequest
) -> JSONResponse:
    """Build only from relative source paths registered inside the completed job."""
    try:
        with _topology_operation_lock(job_id):
            _set_job(
                job_id,
                topology_status="BUILDING",
                message="正在构建光纤拓扑",
            )
            source_paths, project_code = _topology_source_paths(job_id)
            job_directory = _completed_job_directory(job_id)
            dataset = assemble_topology(
                parse_source_bundle(source_paths), project_code=project_code
            )
            quality_issues = validate_topology(dataset)
            manifest = write_topology_package(
                dataset,
                job_directory / "topology",
                quality_issues=quality_issues,
            )
            overview = FibreTopologyQuery(
                load_topology_package(job_directory / "topology")
            ).overview()
            _set_job(
                job_id,
                topology_status="READY",
                message="光纤拓扑构建完成",
            )
            return JSONResponse(
                status_code=201,
                content={"manifest": manifest, "overview": overview.to_record()},
            )
    except Exception as exc:
        try:
            _set_job(
                job_id,
                topology_status="FAILED",
                message="光纤拓扑构建失败",
            )
        except Exception:
            pass
        raise _topology_http_exception(exc) from exc


@app.get("/jobs/{job_id}/topology/status")
def get_fibre_topology_status(job_id: str) -> JSONResponse:
    job_directory = _completed_job_directory(job_id)
    package_directory = job_directory / "topology"
    input_manifest = job_directory / "topology_inputs.json"
    if package_directory.is_dir():
        try:
            package = load_topology_package(package_directory)
            return JSONResponse(
                content={
                    "status": "READY",
                    "job_id": job_id,
                    "dataset_id": package.dataset.dataset_id,
                    "project_code": package.dataset.project_code,
                    "compatibility_warnings": list(package.compatibility_warnings),
                }
            )
        except Exception as exc:
            return JSONResponse(
                content={
                    "status": "INVALID",
                    "job_id": job_id,
                    "code": str(exc).split(":", 1)[0],
                }
            )
    if input_manifest.is_file() and not input_manifest.is_symlink():
        return JSONResponse(content={"status": "REGISTERED", "job_id": job_id})
    return JSONResponse(content={"status": "NOT_CONFIGURED", "job_id": job_id})


@app.get("/jobs/{job_id}/topology")
def get_fibre_topology(job_id: str, pm: Optional[str] = None) -> JSONResponse:
    return JSONResponse(content=_topology_query(job_id).overview(pm_code=pm).to_record())


@app.get("/jobs/{job_id}/topology/search")
def search_fibre_topology(job_id: str, q: str, limit: int = 50) -> JSONResponse:
    payload = [item.to_record() for item in _topology_query(job_id).search(q, limit=limit)]
    return JSONResponse(content=payload)


@app.get("/jobs/{job_id}/topology/objects/{object_code}")
def get_fibre_topology_object(job_id: str, object_code: str) -> JSONResponse:
    try:
        payload = _topology_query(job_id).object_details(object_code).to_record()
    except KeyError as exc:
        raise HTTPException(
            404,
            detail={
                "code": "TOPOLOGY_OBJECT_NOT_FOUND",
                "message": "拓扑对象不存在",
                "context": {"object_code": object_code},
            },
        ) from exc
    return JSONResponse(content=payload)


@app.get("/jobs/{job_id}/topology/cables/{cable_code}/fibres")
def get_fibre_matrix(job_id: str, cable_code: str) -> JSONResponse:
    try:
        payload = _topology_query(job_id).fibre_matrix(cable_code).to_record()
    except KeyError as exc:
        raise HTTPException(404, "光缆不存在") from exc
    return JSONResponse(content=payload)


@app.get("/jobs/{job_id}/topology/fibres/{fibre_id}/trace")
def trace_fibre_topology(
    job_id: str, fibre_id: str, direction: str = "BOTH"
) -> JSONResponse:
    try:
        payload = _topology_query(job_id).trace(
            fibre_id, direction=direction
        ).to_record()
    except KeyError as exc:
        raise HTTPException(404, "纤芯不存在") from exc
    except ValueError as exc:
        raise HTTPException(422, "direction 必须是 UPSTREAM、DOWNSTREAM 或 BOTH") from exc
    return JSONResponse(content=payload)


@app.get("/jobs/{job_id}/topology/cables/{cable_code}/corridor")
def get_fibre_corridor(job_id: str, cable_code: str) -> JSONResponse:
    return JSONResponse(
        content=_topology_query(job_id).corridor(cable_code).to_record()
    )


@app.get("/jobs/{job_id}/topology/cables/{cable_code}/segments")
def get_fibre_corridor_segments(job_id: str, cable_code: str) -> JSONResponse:
    try:
        payload = [
            item.to_record()
            for item in _topology_query(job_id).corridor_segments(cable_code)
        ]
    except KeyError as exc:
        raise HTTPException(404, "光缆不存在") from exc
    return JSONResponse(content=payload)


@app.get("/jobs/{job_id}/topology/quality")
def get_fibre_topology_quality(
    job_id: str,
    severity: Optional[str] = None,
    code: Optional[str] = None,
    object_kind: Optional[str] = None,
    pm: Optional[str] = None,
    blocks_design: Optional[bool] = None,
) -> JSONResponse:
    issues = _topology_query(job_id).quality(
        severity=severity,
        code=code,
        object_kind=object_kind,
        pm_code=pm,
        blocks_design=blocks_design,
    )
    payload = json.loads(dump_json(list(issues), ensure_ascii=False))
    return JSONResponse(content=payload)


@app.post("/jobs/{job_id}/review/analyze")
def analyze_review(job_id: str, payload: Any = Body(None)) -> JSONResponse:
    """Run deterministic smart review against conversion facts or one design version."""
    values = _design_payload(
        payload,
        allowed={"target_type", "version_id"},
        required={"target_type"},
    )
    target_type = _design_text(values, "target_type").upper()
    version_id = (
        _design_text(values, "version_id") if "version_id" in values else None
    )
    try:
        with _review_operation_lock(job_id):
            workspace = _review_workspace(job_id, create_review=True)
            run = workspace.analyze(target_type, version_id=version_id)
            return JSONResponse(content=_serialize_response(workspace.summary(
                run.review_run_id
            )))
    except (ReviewWorkspaceError, ReviewAdapterError, ReviewCatalogError) as exc:
        raise _review_http_exception(exc) from exc


@app.get("/jobs/{job_id}/review")
def get_review(job_id: str) -> JSONResponse:
    """Return the current review run, metrics, findings and relative artifacts."""
    try:
        with _review_operation_lock(job_id):
            workspace = _review_workspace(job_id, create_review=False)
            return JSONResponse(content=_serialize_response(workspace.summary()))
    except (ReviewWorkspaceError, ReviewAdapterError, ReviewCatalogError) as exc:
        raise _review_http_exception(exc) from exc


@app.post("/jobs/{job_id}/review/findings/{finding_id}/decision")
def decide_review_finding(
    job_id: str, finding_id: str, payload: Any = Body(None)
) -> JSONResponse:
    """Append a version-pinned human decision to the current smart-review run."""
    values = _design_payload(
        payload,
        allowed={"decision", "actor", "reason", "expected_revision"},
        required={"decision", "actor", "reason", "expected_revision"},
    )
    revision = values.get("expected_revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise HTTPException(400, "expected_revision 必须是非负整数")
    try:
        with _review_operation_lock(job_id):
            workspace = _review_workspace(job_id, create_review=False)
            current = workspace.summary()
            decision = workspace.record_decision(
                current["review_run_id"],
                finding_id,
                _design_text(values, "decision"),
                _design_text(values, "actor"),
                _design_text(values, "reason"),
                expected_revision=revision,
            )
            summary = workspace.summary(current["review_run_id"])
            summary["review_decision"] = decision.to_record()
            return JSONResponse(content=_serialize_response(summary))
    except (ReviewWorkspaceError, ReviewAdapterError, ReviewCatalogError) as exc:
        raise _review_http_exception(exc) from exc


@app.post("/jobs/{job_id}/design/analyze")
def analyze_design(job_id: str) -> JSONResponse:
    """Freeze one completed GIS delivery and scan its engineering gaps."""
    try:
        with _design_operation_lock(job_id):
            workspace = _design_workspace(job_id, create_design=True)
            workspace.analyze()
            return _design_response(workspace)
    except (DesignWorkspaceError, DesignVersionError, ReviewError) as exc:
        raise _design_http_exception(exc) from exc


@app.get("/jobs/{job_id}/design")
def get_design(job_id: str) -> JSONResponse:
    """Return the current post-conversion assisted-design state."""
    try:
        with _design_operation_lock(job_id):
            workspace = _design_workspace(job_id, require_started=True)
            return _design_response(workspace)
    except (DesignWorkspaceError, DesignVersionError, ReviewError) as exc:
        raise _design_http_exception(exc) from exc


@app.post("/jobs/{job_id}/design/gaps/{gap_id}/decision")
def decide_design_gap(
    job_id: str, gap_id: str, payload: Any = Body(None)
) -> JSONResponse:
    """Append a user qualification decision for one diagnosed gap."""
    values = _design_payload(
        payload,
        allowed={"status", "actor", "reason", "missing_information"},
        required={"status", "actor", "reason"},
    )
    missing_information = (
        _design_string_list(values, "missing_information", allow_empty=True)
        if "missing_information" in values
        else []
    )
    try:
        with _design_operation_lock(job_id):
            workspace = _design_workspace(job_id, require_started=True)
            decision = workspace.record_gap_decision(
                gap_id,
                _design_text(values, "status"),
                _design_text(values, "actor"),
                _design_text(values, "reason"),
                missing_information,
            )
            return _design_response(workspace, gap_decision=decision.to_record())
    except (DesignWorkspaceError, DesignVersionError, ReviewError) as exc:
        raise _design_http_exception(exc) from exc


@app.post("/jobs/{job_id}/design/scenarios")
def generate_design_scenario(
    job_id: str, payload: Any = Body(None)
) -> JSONResponse:
    """Generate a user-requested completion or optimization candidate package."""
    values = _design_payload(
        payload,
        allowed={"mode", "selected_gap_ids", "routing_options"},
        required={"mode", "selected_gap_ids"},
    )
    mode = _design_text(values, "mode").upper()
    selected_gap_ids = _design_string_list(values, "selected_gap_ids")
    routing_options = values.get("routing_options")
    if routing_options is not None and not isinstance(routing_options, dict):
        raise HTTPException(400, "routing_options 必须为对象")
    if mode not in {"COMPLETION", "UPGRADE_OPTIMIZATION"}:
        raise HTTPException(
            400, "mode 仅支持 COMPLETION 或 UPGRADE_OPTIMIZATION"
        )
    if mode != "COMPLETION" and routing_options is not None:
        raise HTTPException(400, "routing_options 目前仅适用于住户接入补全")
    try:
        with _design_operation_lock(job_id):
            workspace = _design_workspace(job_id, require_started=True)
            scenario = (
                workspace.generate_drop_scenario(selected_gap_ids, routing_options=routing_options)
                if mode == "COMPLETION"
                else workspace.generate_optimization_scenario(selected_gap_ids)
            )
            return _design_response(
                workspace, generated_scenario=scenario.to_record()
            )
    except (DesignWorkspaceError, DesignVersionError, ReviewError) as exc:
        raise _design_http_exception(exc) from exc


@app.post("/jobs/{job_id}/design/review")
def review_design_candidate(
    job_id: str, payload: Any = Body(None)
) -> JSONResponse:
    """Preview or atomically apply one version-pinned candidate review action."""
    request_fields = {
        "scenario_id",
        "candidate_id",
        "action",
        "actor",
        "reason",
        "expected_input_version",
        "expected_rule_version",
        "proposed_changes",
        "missing_information",
        "responsible_role",
        "decision_id",
    }
    values = _design_payload(
        payload,
        allowed={"operation", "expected_revision", *request_fields},
        required={
            "operation",
            "scenario_id",
            "candidate_id",
            "action",
            "actor",
            "reason",
            "expected_input_version",
            "expected_rule_version",
        },
    )
    operation = _design_text(values, "operation").upper()
    if operation not in {"PREVIEW", "APPLY"}:
        raise HTTPException(400, "operation 仅支持 PREVIEW 或 APPLY")
    if operation == "APPLY":
        revision = values.get("expected_revision")
        if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
            raise HTTPException(400, "APPLY 必须提供非负整数 expected_revision")
    else:
        revision = None
    request_payload = {key: values[key] for key in request_fields if key in values}
    try:
        request = QgisReviewRequest(**request_payload)
    except (TypeError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from exc
    try:
        with _design_operation_lock(job_id):
            workspace = _design_workspace(job_id, require_started=True)
            session = workspace.open_review_session(request.scenario_id)
            result = (
                session.preview(request)
                if operation == "PREVIEW"
                else session.apply(request, expected_revision=revision)
            )
            return _design_response(
                workspace,
                review_operation=operation,
                review_result=result,
                review_session=session.summary(),
            )
    except (DesignWorkspaceError, DesignVersionError, ReviewError) as exc:
        raise _design_http_exception(exc) from exc


@app.post("/jobs/{job_id}/design/versions")
def create_reviewed_design_version(
    job_id: str, payload: Any = Body(None)
) -> JSONResponse:
    """Create an immutable draft from a dependency-closed approved selection."""
    values = _design_payload(
        payload,
        allowed={"selected_candidate_ids", "actor"},
        required={"selected_candidate_ids", "actor"},
    )
    selected_candidate_ids = _design_string_list(values, "selected_candidate_ids")
    try:
        with _design_operation_lock(job_id):
            workspace = _design_workspace(job_id, require_started=True)
            version = workspace.create_version(
                selected_candidate_ids, actor=_design_text(values, "actor")
            )
            return _design_response(
                workspace,
                design_version={
                    "version_id": version.version_id,
                    "path": version.path.relative_to(workspace.root).as_posix(),
                    "status": version.manifest["status"],
                    "publication_status": version.manifest["publication_status"],
                    "selected_candidate_ids": version.manifest[
                        "selected_candidate_ids"
                    ],
                    "included_candidate_ids": version.manifest[
                        "included_candidate_ids"
                    ],
                    "manifest": version.manifest,
                },
            )
    except (DesignWorkspaceError, DesignVersionError, ReviewError) as exc:
        raise _design_http_exception(exc) from exc


@app.post("/jobs/{job_id}/design/ai/scenarios")
def generate_ai_design_scenarios(
    job_id: str, payload: Any = Body(None)
) -> JSONResponse:
    """Run an evidence-bound local model, then execute only validated intents."""
    values = _design_payload(
        payload,
        allowed={"selected_gap_ids", "model"},
        required={"selected_gap_ids"},
    )
    selected_gap_ids = _design_string_list(values, "selected_gap_ids")
    model = (
        _design_text(values, "model")
        if "model" in values
        else os.environ.get("CAD2GIS_LOCAL_MODEL", "qwen3:4b")
    )
    try:
        planner = _ai_planner(model)
        with _design_operation_lock(job_id):
            workspace = _design_workspace(job_id, require_started=True)
            run = AiDesignService.open(workspace).plan(selected_gap_ids, planner)
            return JSONResponse(
                content=_serialize_response(_ai_run_response(workspace, run.run_id))
            )
    except HTTPException:
        raise
    except (AiPlanningError, AiGuardrailError, ValueError) as exc:
        raise _ai_http_exception(exc) from exc
    except (DesignWorkspaceError, DesignVersionError, ReviewError) as exc:
        raise _design_http_exception(exc) from exc


@app.get("/jobs/{job_id}/design/ai/runs/{run_id}")
def get_ai_design_run(job_id: str, run_id: str) -> JSONResponse:
    """Read one immutable AI planning bundle using only relative artifact names."""
    try:
        with _design_operation_lock(job_id):
            workspace = _design_workspace(job_id, require_started=True)
            return JSONResponse(
                content=_serialize_response(_ai_run_response(workspace, run_id))
            )
    except HTTPException:
        raise
    except (AiPlanningError, AiGuardrailError, ValueError) as exc:
        raise _ai_http_exception(exc) from exc
    except (DesignWorkspaceError, DesignVersionError, ReviewError) as exc:
        raise _design_http_exception(exc) from exc


@app.post("/jobs/{job_id}/design/ai/runs/{run_id}/revise")
def revise_ai_design_run(
    job_id: str, run_id: str, payload: Any = Body(None)
) -> JSONResponse:
    """Create a new run from user-selected refs already present in the evidence packet."""
    values = _design_payload(
        payload,
        allowed={
            "anchor_refs", "via_refs", "route_policy", "actor", "reason",
            "expected_revision",
        },
        required={
            "anchor_refs", "via_refs", "route_policy", "actor", "reason",
            "expected_revision",
        },
    )
    anchor_refs = _design_string_list(values, "anchor_refs")
    via_refs = _design_string_list(values, "via_refs", allow_empty=True)
    route_policy = _design_text(values, "route_policy").upper()
    if route_policy not in {"REUSE_FIRST", "SHORTEST_VALID", "MIN_NEW_BUILD", "BALANCED"}:
        raise HTTPException(400, "route_policy 不受支持")
    revision = values.get("expected_revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise HTTPException(400, "expected_revision 必须是非负整数")
    try:
        with _design_operation_lock(job_id):
            workspace = _design_workspace(job_id, require_started=True)
            previous = _ai_run_response(workspace, run_id)
            packet = previous["evidence_packet"]
            known_refs = {
                str(item.get("object_ref"))
                for item in packet.get("fact_objects", ())
                if item.get("object_ref")
            }
            requested_refs = set(anchor_refs) | set(via_refs)
            if not requested_refs <= known_refs:
                raise HTTPException(
                    422,
                    detail={
                        "code": "AI_ADJUSTMENT_REFERENCE_INVALID",
                        "message": "锚点和途经对象必须来自原证据包",
                        "context": {},
                    },
                )
            feedback = {
                "kind": "USER_ADJUSTMENT",
                "anchor_refs": anchor_refs,
                "via_refs": via_refs,
                "route_policy": route_policy,
                "reason": _design_text(values, "reason"),
            }
            planner = _ai_planner(
                str(previous["model"]), model_digest=str(previous["model_digest"])
            )
            planner.prompt_version = (
                f"{getattr(planner, 'prompt_version', 'ai-design-v1')}"
                f"+user-adjustment-{revision + 1}"
            )
            service = AiDesignService.open(workspace)
            run = service.plan(
                packet["selected_gap_ids"], _FeedbackPlanner(planner, feedback)
            )
            adjustment = service.record_user_adjustment(
                run_id,
                feedback,
                actor=_design_text(values, "actor"),
                expected_revision=revision,
            )
            response = _ai_run_response(workspace, run.run_id)
            response["user_adjustment"] = adjustment
            return JSONResponse(content=_serialize_response(response))
    except HTTPException:
        raise
    except (AiPlanningError, AiGuardrailError, ValueError) as exc:
        raise _ai_http_exception(exc) from exc
    except (DesignWorkspaceError, DesignVersionError, ReviewError) as exc:
        raise _design_http_exception(exc) from exc


@app.post("/jobs/{job_id}/review/insights")
def generate_review_insights(
    job_id: str, payload: Any = Body(None)
) -> JSONResponse:
    """Generate non-authoritative local-model suggestions for a hard review run."""
    values = _design_payload(
        {} if payload is None else payload,
        allowed={"model", "review_run_id"},
        required=set(),
    )
    model = (
        _design_text(values, "model")
        if "model" in values
        else os.environ.get("CAD2GIS_LOCAL_MODEL", "qwen3:4b")
    )
    run_id = (
        _design_text(values, "review_run_id")
        if "review_run_id" in values
        else None
    )
    try:
        retriever, model_client = _insight_dependencies(model)
        with _review_operation_lock(job_id):
            workspace = _review_workspace(job_id, create_review=False)
            insight_run = workspace.generate_insights(
                retriever, model_client, review_run_id=run_id
            )
            summary = workspace.summary(insight_run.review_run_id)
            summary["soft_insights"]["telemetry"] = dict(insight_run.telemetry)
            return JSONResponse(content=_serialize_response(
                summary
            ))
    except HTTPException:
        raise
    except (ReviewWorkspaceError, ReviewAdapterError, ReviewCatalogError) as exc:
        raise _review_http_exception(exc) from exc


@app.post("/jobs/{job_id}/review/insights/{insight_id}/decision")
def decide_review_insight(
    job_id: str, insight_id: str, payload: Any = Body(None)
) -> JSONResponse:
    """Append human disposition to the SoftInsight journal only."""
    values = _design_payload(
        payload,
        allowed={"decision", "actor", "reason", "expected_revision"},
        required={"decision", "actor", "reason", "expected_revision"},
    )
    revision = values.get("expected_revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise HTTPException(400, "expected_revision 必须是非负整数")
    try:
        with _review_operation_lock(job_id):
            workspace = _review_workspace(job_id, create_review=False)
            current = workspace.summary()
            decision = workspace.record_insight_decision(
                current["review_run_id"],
                insight_id,
                _design_text(values, "decision"),
                _design_text(values, "actor"),
                _design_text(values, "reason"),
                expected_revision=revision,
            )
            summary = workspace.summary(current["review_run_id"])
            summary["insight_decision"] = decision
            return JSONResponse(content=_serialize_response(summary))
    except (ReviewWorkspaceError, ReviewAdapterError, ReviewCatalogError) as exc:
        raise _review_http_exception(exc) from exc


@app.post("/jobs/{job_id}/review/ground-truth/evaluate")
async def evaluate_review_ground_truth(
    job_id: str, file: UploadFile = File(...)
) -> JSONResponse:
    """Validate and freeze a human-labelled denominator before reporting metrics."""
    if not str(file.filename or "").lower().endswith(".json"):
        raise HTTPException(400, "冻结真值必须是 JSON 文件")
    content = await file.read(_GROUND_TRUTH_LIMIT + 1)
    if not content or len(content) > _GROUND_TRUTH_LIMIT:
        raise HTTPException(400, "冻结真值文件为空或超过大小限制")
    try:
        content.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise HTTPException(400, "冻结真值必须使用 UTF-8") from exc
    try:
        with _review_operation_lock(job_id):
            workspace = _review_workspace(job_id, create_review=False)
            run_id = workspace.summary()["review_run_id"]
            run = verify_and_load_review(workspace.root / "review" / "runs" / run_id)
            ground_truth_root = workspace.root / "review" / "ground_truth"
            ground_truth_root.mkdir(parents=True, exist_ok=True)
            destination = ground_truth_root / f"{run_id}.json"
            if destination.is_file() and destination.read_bytes() != content:
                raise HTTPException(
                    409,
                    detail={
                        "code": "GROUND_TRUTH_ALREADY_FROZEN",
                        "message": "该审查运行已绑定另一份冻结真值",
                        "context": {},
                    },
                )
            temporary = ground_truth_root / f".{run_id}.upload.tmp"
            if temporary.exists():
                raise HTTPException(409, "冻结真值暂存文件已存在")
            temporary.write_bytes(content)
            try:
                evaluate_ground_truth(run, temporary)
                if not destination.exists():
                    os.replace(temporary, destination)
                else:
                    temporary.unlink()
            except Exception:
                if temporary.is_file():
                    temporary.unlink()
                raise
            return JSONResponse(content=_serialize_response(workspace.summary(run_id)))
    except HTTPException:
        raise
    except GroundTruthError as exc:
        raise _review_http_exception(exc) from exc
    except (ReviewWorkspaceError, ReviewAdapterError, ReviewCatalogError) as exc:
        raise _review_http_exception(exc) from exc


@app.post("/review/pushpk/jobs")
async def import_pushpk_job(file: UploadFile = File(...)) -> JSONResponse:
    """Safely unpack one uploaded ZIP into a generated, isolated review root."""
    filename = str(file.filename or "")
    if not filename.lower().endswith(".zip"):
        raise HTTPException(400, "PushPK 工程必须以 ZIP 上传")
    content = await file.read(_PUSHPK_ARCHIVE_LIMIT + 1)
    if not content or len(content) > _PUSHPK_ARCHIVE_LIMIT:
        raise HTTPException(400, "PushPK ZIP 为空或超过上传限制")
    try:
        archive = zipfile.ZipFile(io.BytesIO(content), "r")
    except (OSError, zipfile.BadZipFile) as exc:
        raise HTTPException(400, "PushPK 上传内容不是有效 ZIP") from exc
    pushpk_job_id = f"PPK-{uuid.uuid4().hex[:20].upper()}"
    base = _pushpk_base()
    destination = base / pushpk_job_id
    try:
        with tempfile.TemporaryDirectory(prefix=".pushpk-import-", dir=base) as temp:
            staging = Path(temp)
            with archive:
                count, total = _extract_zip(archive, staging / "source")
            metadata = {
                "schema_version": "1.0",
                "pushpk_job_id": pushpk_job_id,
                "status": "IMPORTED",
                "source_filename": Path(filename.replace("\\", "/")).name,
                "archive_size_bytes": len(content),
                "file_count": count,
                "uncompressed_size_bytes": total,
                "created_at": _utc_now(),
            }
            (staging / "job.json").write_text(
                json.dumps(metadata, ensure_ascii=False, sort_keys=True, indent=2),
                encoding="utf-8",
            )
            staging.rename(destination)
    except HTTPException:
        raise
    except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
        raise HTTPException(400, f"PushPK ZIP 导入失败: {type(exc).__name__}") from exc
    return JSONResponse(
        status_code=202,
        content={
            **metadata,
            "limits": {
                "max_archive_bytes": _PUSHPK_ARCHIVE_LIMIT,
                "max_entries": _PUSHPK_ENTRY_LIMIT,
                "max_uncompressed_bytes": _PUSHPK_TOTAL_LIMIT,
            },
        },
    )


@app.post("/review/pushpk/jobs/{pushpk_job_id}/analyze")
def analyze_pushpk_job(pushpk_job_id: str) -> JSONResponse:
    """Review an imported PushPK source tree without changing its native data."""
    root = _pushpk_job_root(pushpk_job_id)
    try:
        with _PIPELINE_LOCK:
            catalog = load_rule_catalog("pushpk")
            dataset = load_pushpk_dataset(root / "source", catalog)
            run = ReviewEngine().run(dataset, catalog)
            destination = root / "review" / "runs" / run.review_run_id
            if destination.exists():
                existing = verify_and_load_review(
                    destination, expected_run_id=run.review_run_id
                )
                if existing != run:
                    raise ReviewWorkspaceError("REVIEW_RUN_COLLISION")
            else:
                destination.parent.mkdir(parents=True, exist_ok=True)
                temporary = destination.with_name(f"{destination.name}.tmp")
                if temporary.exists():
                    raise ReviewWorkspaceError("REVIEW_TEMP_EXISTS")
                write_review_artifacts(temporary, run, dataset)
                verify_and_load_review(temporary, expected_run_id=run.review_run_id)
                temporary.rename(destination)
            relative = (
                Path("_pushpk") / pushpk_job_id / "review" / "runs" /
                run.review_run_id
            )
            attachments = dataset.manifest.get("attachments", [])
            payload = {
                **run.to_record(),
                "metrics": calculate_review_metrics(run),
                "native_layers": sorted(dataset.layers),
                "qgis_project_count": len(dataset.manifest.get("qgis_projects", [])),
                "attachment_summary": {
                    "total": len(attachments),
                    "missing": sum(not item.get("exists") for item in attachments),
                    "unsupported": sum(
                        not item.get("extension_supported") for item in attachments
                    ),
                },
                "mapping_gaps": dataset.manifest.get("mapping_gaps", []),
                "artifacts": {
                    "json": (relative / "review.json").as_posix(),
                    "geopackage": (relative / "review.gpkg").as_posix(),
                    "html": (relative / "review.html").as_posix(),
                    "metrics": (relative / "review_metrics.json").as_posix(),
                    "manifest": (relative / "run_manifest.json").as_posix(),
                },
            }
            return JSONResponse(content=_serialize_response(_public_runtime_value(payload)))
    except (PushPkAdapterError, ReviewWorkspaceError, ReviewCatalogError) as exc:
        raise _review_http_exception(exc) from exc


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
      - input_path:服务器本地路径(文件已在服务器时无需上传)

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
        result = subprocess.run([python, str(_PROJECT_ROOT / "scripts/package_corpus_qgis.py"),
            "--delivery", str(out), "--rebuild"],
            env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    except (OSError, subprocess.TimeoutExpired) as ex:
        payload["qgis_build"] = {"status": "failed", "message": str(ex)}
        return
    validation = out / 'qgis-validation.json'
    passed = json.loads(validation.read_text(encoding='utf8')).get('passed') if validation.exists() else False
    payload["qgis_build"] = {"status": "completed" if result.returncode == 0 and passed is True else "failed",
        "message": (result.stdout + result.stderr)[-2000:]}


@app.get("/models")
def local_models():
    from cad2gis.local_models import model_status
    return model_status()


@app.get('/agent/status')
def agent_status():
    return managed_agent.status()


@app.middleware('http')
async def agent_connection_scope(request: Request, call_next):
    token = managed_agent.connection_scope.set(request.headers.get('X-Agent-Connection', ''))
    try:
        return await call_next(request)
    finally:
        managed_agent.connection_scope.reset(token)


class AgentConnectionRequest(BaseModel):
    base_url: str
    api_key: str
    model: str


@app.post('/agent/connections')
def agent_connection_create(payload: AgentConnectionRequest):
    try:
        return managed_agent.register_connection(payload.base_url, payload.api_key, payload.model)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@app.delete('/agent/connections/current')
def agent_connection_delete():
    managed_agent.disconnect(managed_agent.connection_scope.get())
    return {'disconnected': True}


@app.post('/agent/test')
def agent_test():
    """A real, non-project-data inference, never reported as a cached health check."""
    try:
        connection = managed_agent.conversion_settings()
        return api_model_test(connection['llm_model'], connection['llm_base_url'], connection['llm_api_key'])
    except ValueError as exc:
        raise HTTPException(503, detail={'code': 'AGENT_UNAVAILABLE', 'message': str(exc)}) from exc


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
    with tempfile.TemporaryDirectory(prefix="fiberweave_intake_") as folder:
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
        from cad2gis.spatial_review_state import save_spatial_review
        save_spatial_review(OUTPUT_ROOT / job_id, labels, OUTPUT_ROOT / "_spatial_review_cache")
        token = uuid.uuid4().hex[:8]
        (folder / f"human_labels_{token}.json").write_text(json.dumps(labels, ensure_ascii=False), encoding="utf-8")
        (folder / f"evaluation_{token}.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        return result
    except (ValueError, KeyError) as ex:
        raise HTTPException(400, str(ex)) from ex


@app.get("/jobs/{job_id}/spatial-review")
def spatial_review_status(job_id: str):
    from cad2gis.spatial_review_state import load_spatial_review
    if _job_snapshot(job_id)["status"] != "completed":
        raise HTTPException(409, "任务尚未完成")
    try:
        return load_spatial_review(OUTPUT_ROOT / job_id, OUTPUT_ROOT / "_spatial_review_cache")
    except (OSError, ValueError, KeyError) as exc:
        raise HTTPException(400, "空间复核记录不可用或证据已变更") from exc


@app.post("/jobs/{job_id}/spatial-review")
def persist_spatial_review(job_id: str, payload: Any = Body(...)):
    from cad2gis.spatial_review_state import save_spatial_review
    if _job_snapshot(job_id)["status"] != "completed":
        raise HTTPException(409, "任务尚未完成")
    try:
        with _JOBS_LOCK:
            return save_spatial_review(OUTPUT_ROOT / job_id, payload, OUTPUT_ROOT / "_spatial_review_cache")
    except (OSError, ValueError, KeyError) as exc:
        raise HTTPException(400, str(exc)) from exc


class DesktopApp:
    """Serve the built offline SPA and the API on one loopback port."""
    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            path = scope["path"]
            if path.startswith("/api/"):
                scope = dict(scope, path=path[4:], raw_path=path[4:].encode())
            elif path.startswith(
                ("/assets/", "/media/", "/process/", "/result/", "/topology/")
            ) or path == "/":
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
