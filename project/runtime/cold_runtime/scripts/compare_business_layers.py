"""Compare formal CAD2GIS business layers without changing either GPKG."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

import geopandas as gpd
import pyogrio


BUSINESS_LAYERS = (
    "SITE", "BOITE", "PTECH", "IMB",
    "CABLE", "INFRASTRUCTURE", "ZPM", "ZNRO",
)
_IDENTITY_FIELDS = ("CODE", "SOURCE_HANDLE", "HANDLE")


def _layer_names(path: Path) -> set[str]:
    return {str(row[0]) for row in pyogrio.list_layers(path)}


def _scalar(value: Any) -> Any:
    if value is None:
        return None
    try:
        if math.isnan(value):
            return None
    except (TypeError, ValueError):
        pass
    if hasattr(value, "item"):
        value = value.item()
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _rows(frame: gpd.GeoDataFrame) -> list[dict[str, Any]]:
    geometry_name = frame.geometry.name
    scalar_columns = sorted(column for column in frame.columns if column != geometry_name)
    result: list[dict[str, Any]] = []
    for _, row in frame.iterrows():
        scalars = {column: _scalar(row[column]) for column in scalar_columns}
        identity = next(
            (
                str(scalars[field])
                for field in _IDENTITY_FIELDS
                if field in scalars and scalars[field] not in (None, "")
            ),
            "",
        )
        geometry = row[geometry_name]
        result.append({
            "identity": identity,
            "scalars": scalars,
            "geometry_wkb": "" if geometry is None else geometry.wkb_hex,
        })
    return sorted(result, key=lambda item: (
        item["identity"],
        json.dumps(item["scalars"], ensure_ascii=False, sort_keys=True, default=str),
        item["geometry_wkb"],
    ))


def compare_business_layers(
    first: str | Path,
    second: str | Path,
) -> dict[str, dict[str, Any]]:
    """Compare schemas, scalar values, CRS and exact geometry WKB by layer."""
    first_path, second_path = Path(first).resolve(), Path(second).resolve()
    first_layers, second_layers = _layer_names(first_path), _layer_names(second_path)
    result: dict[str, dict[str, Any]] = {}
    for layer in BUSINESS_LAYERS:
        present_first, present_second = layer in first_layers, layer in second_layers
        summary: dict[str, Any] = {
            "present_first": present_first,
            "present_second": present_second,
            "feature_count_first": 0,
            "feature_count_second": 0,
            "column_differences": 0,
            "scalar_differences": 0,
            "geometry_differences": 0,
            "crs_equal": True,
        }
        if not present_first and not present_second:
            summary["equal"] = True
            result[layer] = summary
            continue
        if present_first != present_second:
            summary["equal"] = False
            result[layer] = summary
            continue
        left = gpd.read_file(first_path, layer=layer)
        right = gpd.read_file(second_path, layer=layer)
        left_rows, right_rows = _rows(left), _rows(right)
        left_columns = sorted(str(item) for item in left.columns)
        right_columns = sorted(str(item) for item in right.columns)
        summary["feature_count_first"] = len(left_rows)
        summary["feature_count_second"] = len(right_rows)
        summary["column_differences"] = len(
            set(left_columns).symmetric_difference(right_columns)
        )
        summary["crs_equal"] = str(left.crs) == str(right.crs)
        paired = min(len(left_rows), len(right_rows))
        summary["scalar_differences"] = (
            abs(len(left_rows) - len(right_rows))
            + sum(
                left_rows[index]["scalars"] != right_rows[index]["scalars"]
                for index in range(paired)
            )
        )
        summary["geometry_differences"] = (
            abs(len(left_rows) - len(right_rows))
            + sum(
                left_rows[index]["geometry_wkb"] != right_rows[index]["geometry_wkb"]
                for index in range(paired)
            )
        )
        summary["equal"] = not any((
            summary["column_differences"],
            summary["scalar_differences"],
            summary["geometry_differences"],
            not summary["crs_equal"],
        ))
        result[layer] = summary
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("first")
    parser.add_argument("second")
    args = parser.parse_args(argv)
    result = compare_business_layers(args.first, args.second)
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if all(item["equal"] for item in result.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
