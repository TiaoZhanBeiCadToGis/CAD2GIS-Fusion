from __future__ import annotations

import hashlib
import json
from pathlib import Path

import geopandas as gpd
import pytest
from shapely.geometry import LineString, Point, Polygon


BUSINESS_LAYERS = (
    "SITE", "BOITE", "PTECH", "IMB", "CABLE", "INFRASTRUCTURE", "ZPM", "ZNRO"
)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


@pytest.fixture
def review_job(tmp_path: Path) -> Path:
    root = tmp_path / "review-job"
    gpkg = root / "gpkg" / "facts.gpkg"
    gpkg.parent.mkdir(parents=True)
    geometries = {
        "SITE": Point(0, 0),
        "BOITE": Point(10, 0),
        "PTECH": Point(5, 0),
        "IMB": Point(12, 0),
        "CABLE": LineString([(0, 0), (10, 0)]),
        "INFRASTRUCTURE": LineString([(0, 0), (10, 0)]),
        "ZPM": Polygon([(-1, -1), (20, -1), (20, 2), (-1, 2)]),
        "ZNRO": Polygon([(-2, -2), (21, -2), (21, 3), (-2, 3)]),
    }
    codes = {
        "SITE": "SITE-1", "BOITE": "BOX-1", "PTECH": "PT-1", "IMB": "IMB-1",
        "CABLE": "CAB-1", "INFRASTRUCTURE": "INF-1", "ZPM": "SITE-1", "ZNRO": "NRO-1",
    }
    for index, layer in enumerate(BUSINESS_LAYERS):
        row = {
            "CODE": codes[layer],
            "HANDLE": f"H-{layer}",
            "TYPE": "FAT" if layer == "BOITE" else layer,
            "REF_PM": "SITE-1",
            "ORIGINE": "SITE-1" if layer == "CABLE" else "",
            "EXTREMITE": "BOX-1" if layer == "CABLE" else "",
            "BPE_CODE": "BOX-1" if layer == "IMB" else "",
            "CAPACITE": 16 if layer == "BOITE" else 1,
            "NB_FIBRE_UTIL": 1,
            "geometry": geometries[layer],
        }
        gpd.GeoDataFrame([row], crs="EPSG:3857").to_file(
            gpkg, layer=layer, driver="GPKG", mode="w" if index == 0 else "a"
        )
    manifest = {
        "contract_version": "1.0",
        "conversion_run_id": "review-job",
        "converter": {"rule_version": "CONVERSION-1", "semantic_profile": "synthetic"},
        "crs": {"source_epsg": 3857, "target_epsg": 3857},
        "layer_counts": {layer: 1 for layer in BUSINESS_LAYERS},
        "layer_absence_reasons": {},
        "artifacts": {"geopackage": "gpkg/facts.gpkg"},
        "files": {"geopackage": {"sha256": sha256(gpkg)}},
        "quality_gate": {"passed": True, "error_count": 0},
        "publication_status": "VALIDATED",
    }
    (root / "conversion_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return root
