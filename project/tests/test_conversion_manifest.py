from __future__ import annotations

import json
from pathlib import Path

import pytest
from shapely.geometry import Point

from cad2gis.context import PipelineContext
from cad2gis.conversion_manifest import (
    build_conversion_manifest,
    write_conversion_manifest,
)
from cad2gis.models import GISFeature


BUSINESS_LAYERS = {
    "SITE", "BOITE", "PTECH", "IMB", "CABLE", "INFRASTRUCTURE", "ZPM", "ZNRO",
}


def _context(source: Path) -> PipelineContext:
    source.write_text("0\nEOF\n", encoding="ascii")
    ctx = PipelineContext(input_path=str(source), source_epsg=3857, target_epsg=4326)
    ctx.gis_features = [
        GISFeature(
            handle="S1",
            feature_type="SITE",
            standard_code="4102011",
            geometry=Point(0, 0),
            fixed_props={"CODE": "FDT-01", "TYPE": "FDT"},
        )
    ]
    ctx.stats.update({
        "capabilities": {
            "merged": {
                "homepass_area_service": {"status": "AVAILABLE"},
            }
        },
        "strategy_plan": {"service_strategy": "homepass_fat_area"},
        "validation_items": [],
    })
    return ctx


def test_manifest_has_stable_top_level_contract(tmp_path: Path):
    ctx = _context(tmp_path / "input.dxf")

    manifest = build_conversion_manifest(
        ctx,
        {"primary": Path("gpkg/delivery.gpkg")},
        conversion_run_id="run-1",
    )

    assert manifest["contract_version"] == "1.0"
    assert manifest["conversion_run_id"] == "run-1"
    assert set(manifest["layer_counts"]) == BUSINESS_LAYERS
    assert manifest["layer_counts"]["SITE"] == 1
    assert manifest["capabilities"]["homepass_area_service"]["status"] == "AVAILABLE"
    assert manifest["strategy_plan"]["service_strategy"] == "homepass_fat_area"
    assert manifest["publication_status"] == "STAGING"
    assert manifest["source"]["sha256"]


def test_manifest_rejects_absolute_public_artifact_paths(tmp_path: Path):
    ctx = _context(tmp_path / "input.dxf")

    with pytest.raises(ValueError, match="relative"):
        build_conversion_manifest(ctx, {"primary": tmp_path / "delivery.gpkg"})


def test_manifest_writer_round_trips_json(tmp_path: Path):
    ctx = _context(tmp_path / "input.dxf")
    payload = build_conversion_manifest(ctx, {"primary": Path("delivery.gpkg")})

    destination = write_conversion_manifest(tmp_path / "conversion_manifest.json", payload)

    assert destination.is_file()
    assert json.loads(destination.read_text(encoding="utf-8")) == payload
