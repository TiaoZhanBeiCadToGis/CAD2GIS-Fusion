"""Time a real delivery, including QGIS packaging; retain stage evidence."""
from __future__ import annotations

import argparse
import functools
import json
import runpy
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--timings", required=True, type=Path)
    parser.add_argument("delivery_args", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    from cad2gis import preprocessor, spatial_zone
    from cad2gis.pipeline import Pipeline

    timings = {}

    def wrap(owner, name):
        original = getattr(owner, name)

        @functools.wraps(original)
        def timed(*a, **kw):
            start = time.perf_counter()
            try:
                return original(*a, **kw)
            finally:
                timings[name] = timings.get(name, 0.0) + time.perf_counter() - start
        setattr(owner, name, timed)

    for name in vars(Pipeline):
        if name.startswith("_stage"):
            wrap(Pipeline, name)
    for name in ("merge_broken_lines", "precheck_quality", "fix_geometries",
                 "detect_spatial_zones", "_mark_table_like_elements"):
        wrap(preprocessor, name)
    wrap(spatial_zone, "spatial_dbscan")
    sys.argv = ["build_template_delivery.py", *args.delivery_args]
    start = time.perf_counter()
    status = "failed"
    try:
        runpy.run_path(str(ROOT / "scripts/build_template_delivery.py"), run_name="__main__")
    except SystemExit as exc:
        status = "success" if exc.code in (0, None) else "failed"
        raise
    finally:
        args.timings.parent.mkdir(parents=True, exist_ok=True)
        args.timings.write_text(json.dumps({"status": status,
            "wall_seconds": time.perf_counter() - start, "timings": timings},
            indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
