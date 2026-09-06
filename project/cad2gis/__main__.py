# -*- coding: utf-8 -*-
"""
cad2gis.__main__ — 命令行入口

用法：
  python -m cad2gis --input xx.dxf --output xx.geojson
  python -m cad2gis -i ./data/cad_input/ -o ./data/output/ --batch
  python -m cad2gis -i xx.dwg -o xx.gpkg -f gpkg --enable-llm
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

from .config import AppConfig
from .pipeline import run, run_batch


def _setup_logging(verbose: bool) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


def _ensure_utf8_stdio() -> None:
    """将标准输出/错误流强制为 UTF-8。

    Windows 控制台默认 cp1252/gbk,print 中文(转换摘要/进度)会 UnicodeEncodeError,
    导致流水线跑完后在打印阶段非 0 退出。reconfigure 失败则回退到 utf-8 包装流。
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            import io
            new = io.TextIOWrapper(
                stream.buffer, encoding="utf-8", errors="replace",
                line_buffering=stream.line_buffering,
            )
            if stream is sys.stdout:
                sys.stdout = new
            else:
                sys.stderr = new


def _collect_inputs(path: str) -> list:
    """输入路径 → 文件列表（支持目录批量）"""
    p = Path(path)
    if p.is_dir():
        exts = (".dxf", ".dwg")
        return [str(x) for x in sorted(p.iterdir())
                if x.suffix.lower() in exts]
    if p.is_file():
        return [str(p)]
    return []


def main(argv=None) -> int:
    _ensure_utf8_stdio()
    parser = argparse.ArgumentParser(
        prog="cad2gis.pipeline",
        description="CAD2GIS 通信工程CAD图纸智能转GIS",
    )
    parser.add_argument("-i", "--input", required=True,
                        help="输入 DXF/DWG 文件或目录")
    parser.add_argument("-o", "--output",
                        help="输出路径（文件或目录）")
    parser.add_argument("-f", "--format", dest="output_format",
                        choices=["geojson", "gpkg", "shapefile"],
                        help="输出格式（默认读配置）")
    parser.add_argument("--source-epsg", type=int, default=None,
                        help="源坐标系EPSG（默认读配置 4547）")
    parser.add_argument("--target-epsg", type=int, default=None,
                        help="目标坐标系EPSG（默认读配置，4326=WGS84）")
    parser.add_argument("--enable-llm", action="store_true",
                        help="启用LLM语义增强（低置信度样本触发）")
    parser.add_argument("--keep-legend", action="store_true",
                        help="保留图例区符号（默认过滤图框内线型样本和点符号）")
    parser.add_argument("--config-dir", default=None,
                        help="配置目录（默认项目 config/）")
    parser.add_argument("--semantic-profile", default=None,
                        help="图纸级语义证据 YAML（深度覆盖通用配置）")
    parser.add_argument("--project-profile", default=None,
                        help="人工确认的项目字段回填模板.xlsx")
    parser.add_argument("--code-manifest", default=None,
                        help="上一版本 code_assignment_manifest.csv（稳定续号）")
    parser.add_argument("--fusion-audit", action="store_true",
                        help="启用只读融合审计（不改正式字段和几何）")
    parser.add_argument("--batch", action="store_true",
                        help="批量模式（input 为目录）")
    parser.add_argument("-v", "--verbose", action="store_true",
                        help="详细日志")
    args = parser.parse_args(argv)

    _setup_logging(args.verbose)

    # 加载配置
    config = AppConfig(config_dir=args.config_dir).load()
    if args.semantic_profile:
        config.apply_semantic_profile(args.semantic_profile)
    if args.source_epsg is not None:
        config._raw["source_epsg"] = args.source_epsg
    if args.target_epsg is not None:
        config._raw["target_epsg"] = args.target_epsg
    if args.fusion_audit:
        config._raw.setdefault("fusion_audit", {})["enabled"] = True

    def _progress(msg: str) -> None:
        print(msg)

    try:
        if args.batch or Path(args.input).is_dir():
            inputs = _collect_inputs(args.input)
            if not inputs:
                print(f"目录无 DXF/DWG 文件: {args.input}", file=sys.stderr)
                return 2
            out_dir = args.output or "data/output"
            os.makedirs(out_dir, exist_ok=True)
            ctxs = run_batch(
                inputs, out_dir, config,
                output_format=args.output_format,
                enable_llm=args.enable_llm,
                keep_legend=args.keep_legend,
                on_progress=_progress,
                project_profile=args.project_profile,
                code_manifest=args.code_manifest,
            )
            print(f"\n批量完成: {len(ctxs)} 个文件")
            return 0
        else:
            out = args.output
            fmt = (args.output_format or config.output_format or "gpkg").lower()
            if out and os.path.isdir(out):
                # gpkg/shapefile: 按标准8层分文件双格式,pipeline 内部建 <工程名>/ 子目录
                # geojson: 单文件,拼文件名
                if fmt == "geojson":
                    base = os.path.splitext(os.path.basename(args.input))[0]
                    out = os.path.join(out, f"{base}_out.geojson")
                # else: out 保持目录,pipeline 用作 out_dir
            ctx = run(
                args.input, out, config,
                output_format=args.output_format,
                enable_llm=args.enable_llm,
                keep_legend=args.keep_legend,
                on_progress=_progress,
                project_profile=args.project_profile,
                code_manifest=args.code_manifest,
            )
            print("\n=== 转换摘要 ===")
            s = ctx.summary()
            for k, v in s.items():
                if k == "stats":
                    vi = v.get("validation_items", [])
                    n_err = sum(1 for it in vi if it.get("severity") == "ERROR")
                    print(f"  validation_items: {len(vi)} 项 (ERROR {n_err})")
                else:
                    print(f"  {k}: {v}")
            if ctx.health_report:
                print(f"  健康评分: {ctx.health_report.score:.3f}")
                print(f"  映射率: {ctx.health_report.mapping_rate:.1%}"
                      f" ({ctx.health_report.mapped_entities}/{ctx.health_report.total_entities})")
                n_err = sum(1 for it in ctx.stats.get("validation_items", [])
                            if it["severity"] == "ERROR")
                print(f"  设计检查错误数: {n_err}")
            inv = ctx.stats.get("entity_inventory", {})
            n_unsup = sum((inv.get("unsupported", {}) or {}).values())
            print(f"  CAD图元审计: {sum((inv.get('all', {}) or {}).values())} 图元"
                  f" ({n_unsup} 未支持)")
            rq = ctx.stats.get("review_queue", [])
            print(f"  复核队列: {len(rq)} 项")
            if ctx.stats.get("report_html"):
                print(f"  审计报告: {ctx.stats['report_html']}")
            return 0
    except Exception as ex:
        logging.exception("转换失败")
        print(f"错误: {ex}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
