"""Generate a tiny synthetic FTTH DXF for reproducible smoke testing.

This file is not a benchmark and must never be reported as real engineering data.
"""

from __future__ import annotations

import argparse
import os
import tempfile
from pathlib import Path

os.environ.setdefault("XDG_CACHE_HOME", str(Path(tempfile.gettempdir()) / "cad2gis-cache"))

import ezdxf


def build_demo(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    drawing = ezdxf.new("R2010")
    model = drawing.modelspace()
    model.add_point((0, 0), dxfattribs={"layer": "SITE"})
    model.add_text("PM-01", dxfattribs={"layer": "TEXT", "insert": (0, 0)})
    model.add_point((10, 0), dxfattribs={"layer": "BOITE"})
    model.add_text("PBO-001 16芯 PM-01", dxfattribs={"layer": "TEXT", "insert": (10, 0)})
    model.add_line((0, 0), (10, 0), dxfattribs={"layer": "CABLE"})
    model.add_text("CABLE-001 16F PM-01", dxfattribs={"layer": "TEXT", "insert": (5, 0)})
    drawing.saveas(path)
    return path


def main() -> int:
    parser = argparse.ArgumentParser(description="生成仅供冒烟测试的合成 FTTH DXF")
    parser.add_argument("--output", type=Path, default=Path("data/sample/synthetic_ftth.dxf"))
    args = parser.parse_args()
    print(build_demo(args.output.resolve()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
