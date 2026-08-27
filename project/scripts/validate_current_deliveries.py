# -*- coding: utf-8 -*-
"""Validate the two current country deliveries after topology repair."""

from __future__ import annotations

import json
from pathlib import Path

import geopandas as gpd
from shapely import wkt
from shapely.geometry import Point

try:
    from scripts.validate_morocco_delivery import validate as validate_morocco_delivery
except ModuleNotFoundError:  # direct ``python scripts/...`` execution
    from validate_morocco_delivery import validate as validate_morocco_delivery


ROOT = Path(__file__).resolve().parents[2] / "project" / "data" / "output" / "final"
LAYERS = ("SITE", "BOITE", "PTECH", "IMB", "CABLE", "INFRASTRUCTURE", "ZPM", "ZNRO")
CURRENT_QGZ_NAMES = {
    "Morocco": "AGA-ALB-TR2.qgz",
    "Indonesia": "Gorontalo_Indonesia.qgz",
}


def package(name: str, qgz_name: str) -> tuple[Path, Path]:
    base = ROOT / name
    shape = base / "Shape"
    missing = [
        str(shape / f"{layer}{extension}")
        for layer in LAYERS
        for extension in (".shp", ".shx", ".dbf", ".prj", ".cpg", ".qml", ".qmd")
        if not (shape / f"{layer}{extension}").is_file()
    ]
    if not (shape / qgz_name).is_file():
        missing.append(str(shape / qgz_name))
    if missing:
        raise AssertionError("Incomplete package: " + ", ".join(missing))
    gpkg = next((base / "gpkg").glob("*.gpkg"))
    return shape, gpkg


def main() -> None:
    mshape, morocco = package("Morocco", CURRENT_QGZ_NAMES["Morocco"])
    ishape, indonesia = package("Indonesia", CURRENT_QGZ_NAMES["Indonesia"])
    morocco_result = validate_morocco_delivery(
        morocco,
        mshape / CURRENT_QGZ_NAMES["Morocco"],
        morocco.parent.parent / "audit" / f"{morocco.stem}-audit.gpkg",
    )
    if not morocco_result["ready"]:
        failed = [
            name for name, passed in morocco_result["checks"].items() if not passed
        ]
        raise AssertionError("Morocco strict validation failed: " + ", ".join(failed))

    def validate_fdts(country: str, gpkg: Path, shape_dir: Path):
        boite_frame = gpd.read_file(gpkg, layer="BOITE")
        cable_frame = gpd.read_file(gpkg, layer="CABLE")
        delivered = gpd.read_file(shape_dir / "BOITE.shp")
        records = []
        fdts = boite_frame[boite_frame["TYPE"].fillna("").str.upper().eq("FDT")]
        for _, fdt_row in fdts.iterrows():
            code = str(fdt_row["CODE"])
            linked_frame = cable_frame[
                (cable_frame["ORIGINE"] == code) | (cable_frame["EXTREMITE"] == code)
            ]
            marker = delivered[delivered["CODE"] == code]
            if len(marker) != 1 or linked_frame.empty:
                raise AssertionError(f"{country} {code}: missing marker or linked CABLE")
            point = marker.geometry.iloc[0]
            comment = str(marker.iloc[0].get("COMMENT") or "")
            if not comment.startswith("FDT_WKT="):
                raise AssertionError(f"{country} {code}: delivered FDT footprint is missing")
            footprint = wkt.loads(comment[8:])
            if point.distance(footprint.centroid) > 1e-8:
                raise AssertionError(f"{country} {code}: point is not the rack centre")
            ports = []
            for _, row in linked_frame.iterrows():
                coords = list(row.geometry.coords)
                ports.append(tuple(coords[0] if row["ORIGINE"] == code else coords[-1]))
            ports_on_footprint = sum(
                Point(port).distance(footprint) <= 1e-8 for port in ports
            )
            if ports_on_footprint != len(ports):
                raise AssertionError(
                    f"{country} {code}: {len(ports) - ports_on_footprint} "
                    "CABLE ports do not touch the rendered FDT footprint"
                )
            records.append({
                "code": code,
                "linked_cables": len(linked_frame),
                "unique_source_ports": len(set(ports)),
                "ports_on_footprint": ports_on_footprint,
            })
        return boite_frame, records

    _iboite, indonesia_fdts = validate_fdts("Indonesia", indonesia, ishape)

    ptech = gpd.read_file(indonesia, layer="PTECH")
    infrastructure = gpd.read_file(indonesia, layer="INFRASTRUCTURE")
    distances = [
        min(point.geometry.distance(line) for line in infrastructure.geometry)
        for _, point in ptech.iterrows()
    ]
    if any(distance > 1e-8 for distance in distances):
        raise AssertionError(f"Detached Indonesia PTECH: max={max(distances)}")
    if not ptech["DISPLAY_LABEL"].fillna("").astype(str).str.strip().ne("").all():
        raise AssertionError("Indonesia PTECH has missing source-type labels")

    report = {
        "morocco": {
            "strict_delivery": morocco_result,
        },
        "indonesia": {
            "ptech_total": len(ptech),
            "ptech_on_infrastructure": sum(distance <= 1e-8 for distance in distances),
            "ptech_max_distance": max(distances) if distances else 0.0,
            "ptech_labels": ptech["DISPLAY_LABEL"].value_counts(dropna=False).to_dict(),
            "ptech_identifier_nonempty": int(
                ptech["CODE"].fillna("").astype(str).str.strip().ne("").sum()
            ),
            "fdts": indonesia_fdts,
        },
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
