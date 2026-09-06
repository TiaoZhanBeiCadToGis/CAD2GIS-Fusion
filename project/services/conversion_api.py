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
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

# 允许 `python services/conversion_api.py` 直接跑(把项目根加进 sys.path)
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from cad2gis.config import AppConfig
from cad2gis.conversion_manifest import (
    build_conversion_manifest,
    write_conversion_manifest,
)
from cad2gis.pipeline import Pipeline
from cad2gis.utils import dump_json

logger = logging.getLogger(__name__)

OUTPUT_ROOT = _PROJECT_ROOT / "data" / "output"

app = FastAPI(
    title="CAD2GIS 转换服务",
    description="电信工程 CAD(DWG/DXF)→ GIS 智能转换,FTTH 光纤到户。",
    version="0.1.0",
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
) -> Dict[str, Any]:
    """调 run(),组装 JSON 响应(只吐聚合字段,不暴露原始对象)。"""
    out_dir = str(OUTPUT_ROOT / job_id)
    os.makedirs(out_dir, exist_ok=True)

    # run() 的 output_path 契约:geojson 要文件路径,gpkg/shapefile 要目录
    # (pipeline._stage5b_write 对 geojson 直接写 output_path,对 gpkg/shp 当 out_dir)
    stem = Path(input_path).stem
    if output_format == "geojson":
        run_output = os.path.join(out_dir, f"{stem}_out.geojson")
    else:
        run_output = out_dir

    config = AppConfig().load()
    pipe = Pipeline(config, enable_llm=enable_llm)
    ctx = pipe.run(input_path, run_output, output_format=output_format)

    manifest_name = "conversion_manifest.json"
    existing_outputs = [
        relative_path
        for relative_path in _list_outputs(out_dir)
        if relative_path != manifest_name
    ]
    manifest_payload = build_conversion_manifest(
        ctx,
        {
            f"file_{index:03d}": Path(relative_path)
            for index, relative_path in enumerate(existing_outputs, start=1)
        },
        conversion_run_id=job_id,
        publication_status="STAGING",
    )
    write_conversion_manifest(Path(out_dir) / manifest_name, manifest_payload)

    # 只取 summary() + health + 产物路径,不暴露 gis_features 原始对象
    resp = ctx.summary()
    resp["job_id"] = job_id
    resp["output_format"] = ctx.output_format
    resp["output_dir"] = out_dir                       # job 根目录(产物+报告都在这)
    resp["primary_output"] = ctx.output_path           # 主产物(gpkg目录/geojson文件)
    resp["output_files"] = _list_outputs(out_dir)      # 全部产物相对路径
    resp["report_html"] = ctx.stats.get("report_html")
    resp["report_json"] = ctx.stats.get("report_json")
    resp["download_base"] = f"/files/{job_id}"
    resp["health"] = ctx.health_report  # dataclass,交给 _serialize_response 兜底
    resp["contract_version"] = manifest_payload["contract_version"]
    resp["conversion_manifest"] = manifest_name
    resp["capabilities"] = manifest_payload["capabilities"]
    resp["strategy_plan"] = manifest_payload["strategy_plan"]
    resp["publication_status"] = manifest_payload["publication_status"]
    return _serialize_response(resp)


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
  <label><input type="checkbox" name="enable_llm" value="true"> 启用 LLM(低置信度样本触发,需配 .env)</label>
  <p><button type="submit">开始转换</button></p>
</form><p><small>也可 <code>POST /convert</code> 传 <code>input_path</code>(服务器本地路径)替代上传。</small></p>
</body></html>"""


@app.get("/health")
def health() -> Dict[str, Any]:
    return {"status": "ok", "service": "cad2gis", "version": app.version}


@app.post("/convert")
async def convert(
    file: Optional[UploadFile] = File(None),
    input_path: Optional[str] = Form(None),
    output_format: str = Form("gpkg"),
    enable_llm: bool = Form(False),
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

    tmp_path: Optional[str] = None
    try:
        if file is not None and file.filename:
            # 上传模式:落临时文件
            suffix = Path(file.filename).suffix.lower()
            if suffix not in (".dxf", ".dwg"):
                raise HTTPException(400, f"仅支持 .dxf/.dwg,收到 {suffix}")
            stem = Path(file.filename).stem
            job_id = _new_job_id(stem)
            tmp_path = str(OUTPUT_ROOT / job_id / f"input{suffix}")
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
        resp = _run_pipeline(real_input, job_id, output_format, enable_llm)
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
    return FileResponse(str(target), filename=target.name)


def main() -> int:
    """python -m services.conversion_api 入口。"""
    import uvicorn
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
                        datefmt="%H:%M:%S")
    port = int(os.environ.get("CAD2GIS_PORT", "8000"))
    uvicorn.run("services.conversion_api:app", host="0.0.0.0", port=port, reload=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
