from __future__ import annotations

from pathlib import Path

import pytest

from cad2gis.eja01_reverse_engineering import (
    build_base_model,
    extract_control_totals,
    inventory_sources,
)


SOURCE_ROOT = Path(
    r"D:\挑战杯\2026年挑战杯\人工标注\GIS组提交成果\GIS组逆向工程参考"
)


@pytest.fixture(scope="module")
def source_root() -> Path:
    if not SOURCE_ROOT.exists():
        pytest.skip(f"EJA01 reference bundle is unavailable: {SOURCE_ROOT}")
    return SOURCE_ROOT


def test_source_inventory_preserves_distinct_design_copies(source_root: Path) -> None:
    """Catch collapsing the audit copy into the chosen design baseline."""
    inventory = inventory_sources(source_root)

    assert inventory["source_root"] == str(source_root.resolve())
    assert inventory["selected_paths"]["survey_shape"].endswith(
        r"场勘设计图\场勘设计图\Plan_de_récolement\Shape"
    )
    assert inventory["selected_paths"]["design_shape"].endswith(
        r"完整设计图\Plan_de_récolement\Shape"
    )
    assert inventory["selected_paths"]["audit_shape"].endswith(
        r"Plan_de_récolement\Shape"
    )
    assert len(inventory["optical_workbooks"]) == 8
    assert {item["field_name"] for item in inventory["zpm_field_variants"]} == {
        "REF_PM",
        "REF_SRO",
    }
    assert all(len(item["sha256"]) == 64 for item in inventory["files"])


def test_extract_control_totals_matches_frozen_eja01_counts(source_root: Path) -> None:
    """Catch reading the wrong Shape folder or dropping a GIS layer."""
    controls = extract_control_totals(source_root)

    assert controls["survey"] == {
        "layers": {"SITE": 1, "IMB": 51},
        "demand": {
            "residential": 982,
            "business": 36,
            "total": 1018,
        },
    }
    assert controls["design"]["layers"] == {
        "SITE": 3,
        "BOITE": 118,
        "PTECH": 141,
        "IMB": 51,
        "CABLE": 120,
        "INFRASTRUCTURE": 193,
        "ZPM": 2,
        "ZNRO": 1,
    }
    assert controls["design"]["demand"] == {
        "residential": 982,
        "business": 36,
        "total": 1018,
    }


def test_build_base_model_is_json_serializable_and_keeps_records(source_root: Path) -> None:
    """Catch returning GeoPandas/numpy objects that downstream JSON cannot consume."""
    import json

    model = build_base_model(source_root)

    assert model["controls"]["design"]["layers"]["CABLE"] == 120
    assert len(model["records"]["survey"]["IMB"]) == 51
    assert len(model["records"]["design"]["BOITE"]) == 118
    json.dumps(model, ensure_ascii=False)
