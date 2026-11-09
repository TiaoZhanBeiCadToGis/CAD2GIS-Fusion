"""Compare team/core/web/plugin formal data; preserve every difference in JSON.

Run from the repository root. Paths are CLI parameters, not machine constants.
"""
import argparse
import json
from pathlib import Path
import sys

import geopandas as gpd
import shapely

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cad2gis.delivery_fingerprint import STRICT_FIELDS


def compare(reference, candidate):
    results = {}
    for layer, fields in STRICT_FIELDS.items():
        a, b = [gpd.read_file(path, layer=layer) for path in (reference, candidate)]
        keys = [k for k in ("CODE", "HANDLE") if k in a and k in b]
        a = a.sort_values(keys, na_position="first").reset_index(drop=True)
        b = b.sort_values(keys, na_position="first").reset_index(drop=True)
        changed = {}
        if len(a) == len(b):
            for field in a.columns.intersection(b.columns):
                if field == "geometry":
                    continue
                equal = (a[field].eq(b[field]) | (a[field].isna() & b[field].isna())).fillna(False)
                if not equal.all():
                    changed[field] = int((~equal).sum())
        same_count = len(a) == len(b)
        distance = float(max(shapely.hausdorff_distance(a.to_crs(3857).geometry, b.to_crs(3857).geometry), default=0)) if same_count else None
        results[layer] = {
            "reference_count": len(a), "candidate_count": len(b), "crs_equal": a.crs == b.crs,
            "strict_fields_changed": [f for f in fields if f in changed or (f in a) != (f in b)],
            "all_changed_fields": changed,
            "added_fields": sorted(set(b.columns) - set(a.columns)),
            "removed_fields": sorted(set(a.columns) - set(b.columns)),
            "normalized_wkb_equal": same_count and list(shapely.to_wkb(shapely.normalize(a.geometry))) == list(shapely.to_wkb(shapely.normalize(b.geometry))),
            "max_hausdorff_metres": distance,
            "unspecified_identifiers": sum(int(b[f].astype(str).str.contains("UNSPECIFIED", case=False).sum()) for f in ("CODE", "NOM") if f in b),
        }
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("reference", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    result = compare(args.reference, args.candidate)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    for layer, row in result.items():
        print(layer, row["reference_count"], row["candidate_count"], row["strict_fields_changed"], row["max_hausdorff_metres"])
