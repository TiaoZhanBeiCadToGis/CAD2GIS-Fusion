"""Rebuild the frozen design catalog from generation-only facts, then verify."""
import argparse
from pathlib import Path
import sys

WORK = Path(__file__).resolve().parents[1]
if str(WORK) not in sys.path:
    sys.path.insert(0, str(WORK))
from cad2gis.design.independent_runs import dump, read, verify_generated_run


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', type=Path)
    parser.add_argument('--input', type=Path, required=True)
    args = parser.parse_args()
    report = verify_generated_run(args.run, read(args.input))
    dump(args.run/'independent-verification.json', report)
    print({k: report[k] for k in ['status', 'coverage_buildings', 'units', 'selected_pbo', 'selected_bpe', 'elapsed_s']})
