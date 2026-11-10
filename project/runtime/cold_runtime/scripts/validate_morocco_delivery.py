# -*- coding: utf-8 -*-
"""Validate the clean Morocco eight-layer delivery invariants."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import geopandas as gpd
import pyogrio
from shapely.ops import unary_union


EXPECTED = {"SITE", "BOITE", "PTECH", "IMB", "CABLE", "INFRASTRUCTURE", "ZPM", "ZNRO"}


def validate(gpkg: Path) -> dict:
    layers = {str(row[0]) for row in pyogrio.list_layers(gpkg)}
    frames = {name: gpd.read_file(gpkg, layer=name) for name in layers}
    boite = frames.get("BOITE", gpd.GeoDataFrame())
    cable = frames.get("CABLE", gpd.GeoDataFrame())
    infrastructure = frames.get("INFRASTRUCTURE", gpd.GeoDataFrame())
    pbos = boite[boite.get("TYPE", "") == "PBO"] if not boite.empty else boite
    cable_union = unary_union(cable.geometry) if not cable.empty else None
    pbo_distances = [float(geometry.distance(cable_union)) for geometry in pbos.geometry]
    covered = 0
    if not cable.empty and not infrastructure.empty:
        covered = sum(
            any(geometry.equals_exact(carrier, 1e-10) for carrier in infrastructure.geometry)
            for geometry in cable.geometry
        )
    fdt = boite[boite.get("TYPE", "") == "FDT"] if not boite.empty else boite
    fdt_code = str(fdt.iloc[0].get("CODE") or "") if len(fdt) else ""
    rack_ports = 0
    if fdt_code and not cable.empty:
        rack_ports = sum(
            str(row.get("ORIGINE") or "") == fdt_code
            or str(row.get("EXTREMITE") or "") == fdt_code
            for _, row in cable.iterrows()
        )
    self_loops = 0
    zero_length_cables = 0
    if not cable.empty:
        self_loops = sum(
            bool(str(row.get("ORIGINE") or ""))
            and str(row.get("ORIGINE") or "") == str(row.get("EXTREMITE") or "")
            for _, row in cable.iterrows()
        )
        zero_length_cables = sum(float(geometry.length) <= 1e-15 for geometry in cable.geometry)
    all_crs = sorted({str(frame.crs) for frame in frames.values()})
    bounds = cable.total_bounds.tolist() if not cable.empty else []
    checks = {
        "exact_eight_layers": layers == EXPECTED,
        "all_layers_epsg_4326": all_crs == ["EPSG:4326"],
        "wgs84_bounds_valid": bool(bounds) and -180 <= bounds[0] <= bounds[2] <= 180 and -90 <= bounds[1] <= bounds[3] <= 90,
        "no_synthetic_imm_points": len(frames.get("IMB", [])) == 0,
        "zpm_present": len(frames.get("ZPM", [])) == 1,
        "znro_present": len(frames.get("ZNRO", [])) == 1,
        "every_pbo_on_cable": bool(pbo_distances) and max(pbo_distances) <= 1e-12,
        "every_cable_has_infrastructure": covered == len(cable),
        "fdt_is_area": len(fdt) == 1 and fdt.geometry.iloc[0].geom_type in {"Polygon", "MultiPolygon"},
        "rack_has_multiple_preserved_ports": rack_ports >= 2,
        "no_cable_self_loops": self_loops == 0,
        "no_zero_length_cables": zero_length_cables == 0,
    }
    return {
        "ready": all(checks.values()),
        "checks": checks,
        "layer_counts": {name: len(frame) for name, frame in sorted(frames.items())},
        "crs": all_crs,
        "cable_bounds": bounds,
        "pbo_count": len(pbos),
        "pbo_max_distance_to_cable": max(pbo_distances) if pbo_distances else None,
        "cables_covered_by_infrastructure": f"{covered}/{len(cable)}",
        "preserved_rack_port_links": rack_ports,
        "cable_self_loops": self_loops,
        "zero_length_cables": zero_length_cables,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("gpkg", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = validate(args.gpkg)
    rendered = json.dumps(result, ensure_ascii=False, indent=2)
    print(rendered)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
    return 0 if result["ready"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
