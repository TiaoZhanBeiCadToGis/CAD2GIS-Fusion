"""Batch command wrapper. Run from project: python scripts/batch_convert.py data/sample"""

from __future__ import annotations

import sys
import os
import tempfile
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[1]
os.environ.setdefault("XDG_CACHE_HOME", str(Path(tempfile.gettempdir()) / "cad2gis-cache"))
sys.path.insert(0, str(PROJECT_DIR / "src"))

from cad2gis.pipeline import CAD2GISPipeline  # noqa: E402
from cad2gis.settings import AppSettings  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="批量转换目录内的 DXF 文件")
    parser.add_argument("input_dir", type=Path)
    parser.add_argument("--output-dir", type=Path, default=PROJECT_DIR / "data" / "output")
    parser.add_argument("--config", type=Path, default=PROJECT_DIR / "config" / "default_config.yaml")
    parser.add_argument("--crs", default=None)
    args = parser.parse_args(argv)
    pipeline = CAD2GISPipeline(AppSettings.load(args.config, crs=args.crs))
    sources = sorted(args.input_dir.glob("*.dxf"))
    if not sources:
        parser.error("目录内没有 DXF 文件。")
    failures = 0
    for source in sources:
        try:
            result = pipeline.run(source, args.output_dir / source.stem)
            print(f"OK {source.name}: {result.counters['mapped_features']} 要素")
        except (OSError, ValueError) as error:
            failures += 1
            print(f"FAIL {source.name}: {error}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
