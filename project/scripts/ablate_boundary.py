"""Run FiberWeave's real Morocco/Indonesia boundary ablations."""

import argparse
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cad2gis.design.ablation import DEFAULT_INPUTS, DEFAULT_UTM, run_real_ablation


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--country", choices=sorted(DEFAULT_INPUTS), required=True)
    parser.add_argument("--input", type=Path)
    parser.add_argument("--target-crs")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    payload = run_real_ablation(args.country, path=args.input, target_crs=args.target_crs or DEFAULT_UTM[args.country])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(json.dumps({
        "output": str(args.output),
        "country": args.country,
        "snapshot_sha256": payload["snapshot_sha256"],
        "baseline": payload["baseline"],
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
