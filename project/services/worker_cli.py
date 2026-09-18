# -*- coding: utf-8 -*-
"""JSON-lines worker used by the QGIS plugin process boundary."""

from __future__ import annotations

import argparse
import json

from cad2gis.application import ConversionRequest, convert


def _emit(event_type: str, **payload) -> None:
    print(
        json.dumps({"type": event_type, **payload}, ensure_ascii=False),
        flush=True,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cad2gis-worker")
    parser.add_argument("--input", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument(
        "--format", dest="output_format",
        choices=("gpkg", "shapefile", "geojson"), default="gpkg",
    )
    parser.add_argument("--config-dir")
    parser.add_argument("--semantic-profile")
    parser.add_argument("--project-profile")
    parser.add_argument("--code-manifest")
    parser.add_argument("--source-epsg", type=int)
    parser.add_argument("--target-epsg", type=int)
    parser.add_argument("--llm-model")
    parser.add_argument("--llm-provider", choices=("ollama", "api"), default="ollama")
    parser.add_argument("--llm-base-url")
    parser.add_argument("--enable-llm", action="store_true")
    parser.add_argument("--keep-legend", action="store_true")
    return parser


def main(argv=None) -> int:
    import sys
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(argv)
    from services.host_performance import enable_interactive_performance
    enable_interactive_performance()
    import os
    request = ConversionRequest(
        input_path=args.input,
        output_dir=args.output_dir,
        output_format=args.output_format,
        enable_llm=args.enable_llm,
        llm_model=args.llm_model,
        llm_provider=args.llm_provider,
        llm_base_url=args.llm_base_url,
        llm_api_key=os.environ.pop("FIBERWEAVE_LLM_API_KEY", None),
        keep_legend=args.keep_legend,
        config_dir=args.config_dir,
        semantic_profile=args.semantic_profile,
        project_profile=args.project_profile,
        code_manifest=args.code_manifest,
        source_epsg=args.source_epsg,
        target_epsg=args.target_epsg,
    )
    try:
        result = convert(
            request,
            on_progress=lambda message: _emit("progress", message=str(message)),
        )
        _emit("result", payload=result.to_dict())
        return 0
    except Exception as ex:
        _emit("error", error_type=type(ex).__name__, message=str(ex))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
