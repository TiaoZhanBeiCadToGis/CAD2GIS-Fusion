import json
import sqlite3
from hashlib import sha256

import geopandas as gpd
from shapely.geometry import Point

from scripts.compare_business_layers import compare_business_layers
from scripts.export_fusion_audit_preview import export_preview


def _sqlite_table_names(path):
    with sqlite3.connect(path) as connection:
        rows = connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        ).fetchall()
    return {row[0] for row in rows}


def test_preview_export_writes_audit_tables_without_touching_business_source(tmp_path):
    source = tmp_path / "business.gpkg"
    report = tmp_path / "report.json"
    output = tmp_path / "fusion_preview.gpkg"
    gpd.GeoDataFrame(
        {"CODE": ["SITE-1"]}, geometry=[Point(0, 0)], crs="EPSG:4326",
    ).to_file(source, layer="SITE", driver="GPKG")
    source_hash = sha256(source.read_bytes()).hexdigest()
    report.write_text(json.dumps({"fusion_audit": {
        "relations": {"issues": [{"issue_type": "DUPLICATE_STABLE_ID"}]},
        "field_decisions": [],
        "code_dependencies": {},
        "fibre_allocations": {"candidates": [], "unresolved": []},
    }}), encoding="utf-8")

    export_preview(source, report, output)

    assert sha256(source.read_bytes()).hexdigest() == source_hash
    assert "AUDIT_RELATION_ISSUES" in _sqlite_table_names(output)
    assert "AUDIT_FIBRE_ALLOCATIONS" in _sqlite_table_names(output)


def test_preview_export_refuses_overwrite(tmp_path):
    source = tmp_path / "business.gpkg"
    report = tmp_path / "report.json"
    gpd.GeoDataFrame(
        {"CODE": ["SITE-1"]}, geometry=[Point(0, 0)], crs="EPSG:4326",
    ).to_file(source, layer="SITE", driver="GPKG")
    report.write_text('{"fusion_audit": {}}', encoding="utf-8")

    try:
        export_preview(source, report, source)
    except ValueError as ex:
        assert "same" in str(ex).lower()
    else:
        raise AssertionError("source/output identity must be rejected")


def test_business_comparator_detects_geometry_change(tmp_path):
    first = tmp_path / "first.gpkg"
    second = tmp_path / "second.gpkg"
    gpd.GeoDataFrame(
        {"CODE": ["SITE-1"]}, geometry=[Point(0, 0)], crs="EPSG:4326",
    ).to_file(first, layer="SITE", driver="GPKG")
    gpd.GeoDataFrame(
        {"CODE": ["SITE-1"]}, geometry=[Point(1, 0)], crs="EPSG:4326",
    ).to_file(second, layer="SITE", driver="GPKG")

    result = compare_business_layers(first, second)

    assert result["SITE"]["equal"] is False
    assert result["SITE"]["geometry_differences"] == 1
    assert all(result[layer]["equal"] for layer in result if layer != "SITE")
