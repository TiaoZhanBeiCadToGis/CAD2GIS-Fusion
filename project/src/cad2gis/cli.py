"""Command-line entry point used by scripts, CI and the QGIS adapter."""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("XDG_CACHE_HOME", str(Path(tempfile.gettempdir()) / "cad2gis-cache"))

from cad2gis.contracts import ConversionRecord
from cad2gis.ingest import DWGConverter
from cad2gis.pipeline import CAD2GISPipeline
from cad2gis.settings import AppSettings


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cad2gis", description="FTTH CAD→GIS 语义转换与质量校验")
    parser.add_argument("input", type=Path, help="输入 DXF 或 DWG 文件；DWG 将自动转换为 DXF。")
    parser.add_argument("--config", type=Path, default=Path(__file__).resolve().parents[2] / "config" / "default_config.yaml")
    parser.add_argument("--output-dir", type=Path, default=None)
    parser.add_argument("--crs", default=None, help="源 CAD 的 CRS，例如 EPSG:4326。")
    parser.add_argument("--enable-llm", action="store_true", help="仅启用配置过的可选 LLM 网关。")
    parser.add_argument("--verbose", action="store_true", help="输出流水线阶段进度。")
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(argv)
    settings = AppSettings.load(args.config, crs=args.crs, llm_enabled=args.enable_llm or None)
    progress = (lambda stage, message: print(f"[{stage.value}] {message}")) if args.verbose else None

    input_file = args.input
    conversion_record: ConversionRecord | None = None
    if input_file.suffix.lower() == ".dwg":
        if progress:
            print("[preprocess] 检测到 DWG 输入，启动自动转换")
        converter = DWGConverter(settings.dwg)
        conversion_record = converter.convert(input_file, settings.output_dir)
        input_file = Path(conversion_record.converted_file)
        if progress:
            print(f"[preprocess] 转换完成：{conversion_record.converter_name} → {input_file.name}")

    result = CAD2GISPipeline(settings).run(
        input_file, args.output_dir, on_progress=progress, conversion_record=conversion_record,
    )
    print(f"完成：{result.output_gpkg or '未产生业务要素'}")
    print(f"报告：{result.report_html}")
    if conversion_record:
        print(f"DWG转换：{conversion_record.converter_name}（{conversion_record.converter_version or '版本未知'}），耗时 {conversion_record.duration_seconds}s")
    print(
        f"要素={result.counters['mapped_features']}，复核={result.counters['review_required']}，"
        f"错误={result.counters['validation_errors']}，警告={result.counters['validation_warnings']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
