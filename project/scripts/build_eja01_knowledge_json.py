"""Build the EJA01 machine-readable knowledge baseline and test scenarios."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from cad2gis.eja01_reverse_engineering import (  # noqa: E402
    build_base_model,
    build_knowledge_baseline,
    build_test_scenarios,
)


def write_json(path: Path, payload: object) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("source_root", type=Path)
    parser.add_argument("output_dir", type=Path)
    args = parser.parse_args()

    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    baseline = build_knowledge_baseline(args.source_root)
    scenarios = build_test_scenarios(build_base_model(args.source_root))
    baseline_path = output_dir / "EJA01开发基线.json"
    scenarios_path = output_dir / "EJA01测试场景.json"
    write_json(baseline_path, baseline)
    write_json(scenarios_path, scenarios)
    print("wrote EJA01 development baseline JSON")
    print("wrote EJA01 test-scenario JSON")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
