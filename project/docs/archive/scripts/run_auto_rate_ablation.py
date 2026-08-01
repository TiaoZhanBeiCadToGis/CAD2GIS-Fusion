# -*- coding: utf-8 -*-
"""Run A0-A4 automatic-rate ablations without editing project configuration.

Example:
  python scripts/run_auto_rate_ablation.py \
      data/cad_input/morocco.dxf data/cad_input/indonesia.dxf \
      --output-dir data/output/auto_rate_ablation
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_DIR))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")

from cad2gis.config import AppConfig
from cad2gis.pipeline import Pipeline


SCENARIOS = (
    ("A0_rule", False, False, False, False, False),
    ("A1_rule_geometry", True, True, False, False, False),
    ("A2_rule_geometry_spatial", True, True, True, False, False),
    ("A3_rule_geometry_spatial_topology", True, True, True, True, False),
    ("A4_rule_geometry_spatial_topology_llm", True, True, True, True, True),
)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", nargs="+", help="DXF/DWG input files")
    parser.add_argument(
        "--output-dir",
        default=str(PROJECT_DIR / "data" / "output" / "auto_rate_ablation"),
    )
    parser.add_argument("--config-dir", default=None)
    parser.add_argument("--format", choices=("geojson", "gpkg"), default="geojson")
    parser.add_argument(
        "--skip-llm",
        action="store_true",
        help="Skip A4 when no compatible API should be contacted",
    )
    parser.add_argument(
        "--scenario",
        action="append",
        choices=[item[0] for item in SCENARIOS],
        help="Run only selected scenario(s); repeat the option for multiple.",
    )
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    root = Path(args.output_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    rows = []
    for input_name in args.inputs:
        input_path = Path(input_name).resolve()
        for (
            scenario,
            object_enabled,
            geometry_enabled,
            spatial_enabled,
            topology_enabled,
            llm_enabled,
        ) in SCENARIOS:
            if args.scenario and scenario not in args.scenario:
                continue
            if args.skip_llm and llm_enabled:
                continue
            config = AppConfig(args.config_dir).load()
            settings = dict(config.get("auto_rate") or {})
            settings.update(
                {
                    "enabled": True,
                    "object_assembly_enabled": object_enabled,
                    "geometry_enabled": geometry_enabled,
                    "spatial_enabled": spatial_enabled,
                    "topology_enabled": topology_enabled,
                    "llm_context_enabled": llm_enabled,
                    "promote_verified_candidates": False,
                }
            )
            config._raw["auto_rate"] = settings
            destination = root / input_path.stem / scenario
            destination.mkdir(parents=True, exist_ok=True)
            output_path = destination / f"{input_path.stem}.{args.format}"
            ctx = Pipeline(config, enable_llm=llm_enabled).run(
                str(input_path),
                str(output_path),
                output_format=args.format,
            )
            inference = ctx.stats.get("context_inference") or {}
            llm = ctx.stats.get("llm_context") or {}
            rows.append(
                {
                    "input": str(input_path),
                    "scenario": scenario,
                    "mapped_features": len(ctx.gis_features),
                    "auto_conversion_rate": ctx.stats.get(
                        "auto_conversion_rate", 0.0
                    ),
                    "effective_auto_rate": ctx.stats.get(
                        "effective_auto_rate", 0.0
                    ),
                    "review_required": len(ctx.stats.get("review_queue") or []),
                    "candidate_review_objects": ctx.stats.get(
                        "candidate_review_objects", 0
                    ),
                    "candidate_coverage_rate": ctx.stats.get(
                        "candidate_coverage_rate", 0.0
                    ),
                    "route_candidate_counts": inference.get(
                        "route_candidate_counts", {}
                    ),
                    "endpoint_linking": ctx.stats.get("endpoint_linking", {}),
                    "llm_context": llm,
                    "report_json": ctx.stats.get("report_json"),
                }
            )
            print(json.dumps(rows[-1], ensure_ascii=False))
    summary = {
        "promotion_policy": "candidate_only_pending_human_validation",
        "rows": rows,
    }
    summary_path = root / "ablation_summary.json"
    summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"summary={summary_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
