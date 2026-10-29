# -*- coding: utf-8 -*-
"""Stable application boundary shared by CLI, HTTP and QGIS hosts.

The conversion pipeline remains the only place that implements CAD/GIS
semantics.  Host integrations submit a :class:`ConversionRequest` here and
receive a JSON-safe :class:`ConversionResult`; they must not call individual
pipeline stages or recreate telecom rules in their own UI code.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, is_dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from .exceptions import CAD2GISError, ConfigError, OutputError, ParseError


ProgressCallback = Optional[Callable[[str], None]]
SUPPORTED_FORMATS = {"geojson", "gpkg", "shapefile"}
SUPPORTED_INPUTS = {".dxf", ".dwg"}


@dataclass(frozen=True)
class ConversionRequest:
    input_path: str
    output_dir: str
    output_format: str = "gpkg"
    enable_llm: bool = False
    llm_model: Optional[str] = None
    llm_provider: str = "ollama"
    llm_base_url: Optional[str] = None
    llm_api_key: Optional[str] = field(default=None, repr=False)
    keep_legend: bool = False
    config_dir: Optional[str] = None
    semantic_profile: Optional[str] = None
    project_profile: Optional[str] = None
    code_manifest: Optional[str] = None
    source_epsg: Optional[int] = None
    target_epsg: Optional[int] = None


@dataclass(frozen=True)
class ConversionResult:
    input_path: str
    output_dir: str
    output_format: str
    primary_output: str
    output_files: list[str]
    summary: Dict[str, Any]
    health: Any
    report_html: Optional[str]
    report_json: Optional[str]

    def to_dict(self) -> Dict[str, Any]:
        payload = dict(self.summary)
        payload.update({
            "input_path": self.input_path,
            "output_dir": self.output_dir,
            "output_format": self.output_format,
            "primary_output": self.primary_output,
            "output_files": list(self.output_files),
            "report_html": self.report_html,
            "report_json": self.report_json,
            "health": _json_value(self.health),
        })
        return _json_value(payload)


def _json_value(value: Any) -> Any:
    if is_dataclass(value) and not isinstance(value, type):
        return _json_value(asdict(value))
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_value(item) for item in value]
    return value


def _validate_request(request: ConversionRequest) -> tuple[Path, Path, str]:
    input_path = Path(request.input_path).expanduser().resolve()
    if not input_path.is_file():
        raise ParseError(f"输入 CAD 文件不存在: {input_path}")
    if input_path.suffix.lower() not in SUPPORTED_INPUTS:
        raise ParseError(f"仅支持 DXF/DWG，收到: {input_path.suffix or '<无扩展名>'}")

    output_format = str(request.output_format or "gpkg").lower()
    if output_format not in SUPPORTED_FORMATS:
        raise OutputError(
            f"输出格式必须为 {sorted(SUPPORTED_FORMATS)}，收到: {output_format}"
        )

    output_dir = Path(request.output_dir).expanduser().resolve()
    if output_dir.exists() and not output_dir.is_dir():
        raise OutputError(f"输出位置不是目录: {output_dir}")

    for label, candidate in (
        ("语义 profile", request.semantic_profile),
        ("项目字段模板", request.project_profile),
        ("CODE 清单", request.code_manifest),
    ):
        if candidate and not Path(candidate).expanduser().is_file():
            raise ConfigError(f"{label}不存在: {candidate}")
    if request.config_dir and not Path(request.config_dir).expanduser().is_dir():
        raise ConfigError(f"配置目录不存在: {request.config_dir}")
    return input_path, output_dir, output_format


def _artifact_names(output_dir: Path) -> list[str]:
    if not output_dir.is_dir():
        return []
    return [
        path.relative_to(output_dir).as_posix()
        for path in sorted(output_dir.rglob("*"))
        if path.is_file()
    ]


def convert(
    request: ConversionRequest,
    on_progress: ProgressCallback = None,
) -> ConversionResult:
    """Execute one conversion through the shared pipeline contract."""

    input_path, output_dir, output_format = _validate_request(request)
    output_dir.mkdir(parents=True, exist_ok=True)

    # Imports stay inside the use case so lightweight hosts can inspect and
    # validate requests without importing GeoPandas/GDAL/QGIS at startup.
    from .config import AppConfig
    from .pipeline import run

    config_dir = (
        Path(request.config_dir).expanduser().resolve()
        if request.config_dir else None
    )
    config = AppConfig(config_dir=config_dir).load()
    config._raw["review_workbench_enabled"] = True
    if request.semantic_profile:
        config.apply_semantic_profile(
            Path(request.semantic_profile).expanduser().resolve()
        )
    # A missing CRS is evidence, not a UI default.  Override the pipeline only
    # when the operator explicitly supplied a value.
    if request.source_epsg is not None:
        config._raw["source_epsg"] = int(request.source_epsg)
        config._raw["source_epsg_explicit"] = True
    if request.target_epsg is not None:
        config._raw["target_epsg"] = int(request.target_epsg)
        config._raw["target_epsg_explicit"] = True

    effective_llm = bool(request.enable_llm)
    if effective_llm and request.llm_provider == "api":
        from .api_models import settings
        try:
            base, key = settings(request.llm_base_url, request.llm_api_key)
            if not request.llm_model:
                raise ValueError("请选择 API 模型。")
            config._raw.update(llm_provider="api", llm_model=request.llm_model,
                               llm_base_url=base, llm_api_key=key, llm_model_digest="")
        except ValueError as ex:
            effective_llm = False
            message = f"API 模型不可用，已自动改用既有规则继续转换。{ex}"
            config._raw["llm_runtime_status"] = {"requested": True, "enabled": False,
                "provider": "api", "model": request.llm_model, "status": "rules_fallback",
                "reason": "model_unavailable", "message": message}
            if on_progress:
                on_progress(message)
    elif effective_llm:
        from .local_models import require_model
        model = request.llm_model or "qwen3:1.7b"
        try:
            state = require_model(model)
        except ValueError as ex:
            # Optional inference must never prevent deterministic conversion.
            effective_llm = False
            message = f"本地模型不可用，已自动改用既有规则继续转换。{ex}"
            config._raw["llm_runtime_status"] = {
                "requested": True, "enabled": False, "model": model,
                "status": "rules_fallback", "reason": "model_unavailable",
                "message": message,
            }
            if on_progress:
                on_progress(message)
    if effective_llm and request.llm_provider != "api":
        digest = next((m.get("digest") for m in state["models"] if m["id"] == model), None)
        import os
        cache_root = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / ".cache"))) / "FiberWeave"
        config._raw.update(llm_provider="ollama", llm_model=model,
                           llm_model_digest=digest,
                           llm_skill_cache_path=str(cache_root / "semantic_proposals.sqlite3"),
                           llm_cache_path=str(output_dir / "audit/llm_cache.json"))

    run_output = (
        output_dir / f"{input_path.stem}_out.geojson"
        if output_format == "geojson" else output_dir
    )
    try:
        context = run(
            str(input_path),
            str(run_output),
            config,
            output_format=output_format,
            enable_llm=effective_llm,
            keep_legend=bool(request.keep_legend),
            on_progress=on_progress,
            project_profile=request.project_profile,
            code_manifest=request.code_manifest,
        )
    except CAD2GISError:
        raise
    except Exception as ex:
        raise CAD2GISError(f"转换执行失败: {ex}", source_file=str(input_path)) from ex

    # Publish the same additive result contract to HTTP, CLI and QGIS hosts.
    from .conversion_manifest import build_conversion_manifest, write_conversion_manifest

    manifest_name = "conversion_manifest.json"
    manifest_payload = build_conversion_manifest(
        context,
        {f"file_{index:03d}": Path(name)
         for index, name in enumerate(_artifact_names(output_dir), start=1)
         if name != manifest_name},
        conversion_run_id=output_dir.name,
        publication_status="STAGING",
    )
    write_conversion_manifest(output_dir / manifest_name, manifest_payload)
    from .delivery_workflow import write_workflow
    workflow = write_workflow(output_dir, manifest_payload, stats=context.stats)
    manifest_payload['workflow'] = {key:workflow[key] for key in ('schema_version','source_sha256','engineering_approval')}
    manifest_payload['workflow']['path'] = 'workflow.json'
    manifest_payload['artifacts'].update(workflow['artifacts'])
    manifest_payload['artifacts'].update(workflow='workflow.html', workflow_manifest='workflow.json')
    write_conversion_manifest(output_dir / manifest_name, manifest_payload)
    summary = _json_value(context.summary())
    summary.update({
        "contract_version": manifest_payload["contract_version"],
        "conversion_manifest": manifest_name,
        "capabilities": manifest_payload["capabilities"],
        "strategy_plan": manifest_payload["strategy_plan"],
        "publication_status": manifest_payload["publication_status"],
    })
    stats = summary.get("stats", {}) if isinstance(summary, dict) else {}
    return ConversionResult(
        input_path=str(input_path),
        output_dir=str(output_dir),
        output_format=str(context.output_format or output_format),
        primary_output=str(context.output_path or run_output),
        output_files=_artifact_names(output_dir),
        summary=summary,
        health=context.health_report,
        report_html=str(stats.get("report_html")) if stats.get("report_html") else None,
        report_json=str(stats.get("report_json")) if stats.get("report_json") else None,
    )
