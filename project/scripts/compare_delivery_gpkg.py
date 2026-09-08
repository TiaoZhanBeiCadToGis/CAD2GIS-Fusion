"""Compare every GPKG layer's CRS, ordered WKB and non-geometry fields."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import geopandas as gpd
from pandas.testing import assert_frame_equal


def compare(left: Path, right: Path) -> dict:
    left_layers = list(gpd.list_layers(left)["name"])
    right_layers = list(gpd.list_layers(right)["name"])
    assert left_layers == right_layers, (left_layers, right_layers)
    results = {}
    for name in left_layers:
        a = gpd.read_file(left, layer=name)
        b = gpd.read_file(right, layer=name)
        assert a.crs == b.crs, name
        assert list(a.geometry.to_wkb()) == list(b.geometry.to_wkb()), name
        assert_frame_equal(a.drop(columns=a.geometry.name), b.drop(columns=b.geometry.name))
        results[name] = {"rows": len(a), "crs_equal": True,
                         "ordered_wkb_equal": True, "all_fields_equal": True}
    return {"equal": True, "left": str(left), "right": str(right), "layers": results}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("left", type=Path)
    parser.add_argument("right", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = compare(args.left, args.right)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
