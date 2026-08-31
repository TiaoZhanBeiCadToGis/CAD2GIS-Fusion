from __future__ import annotations

import json
from pathlib import Path


def test_delivery_regression_contract_is_complete_and_consistent():
    project = Path(__file__).resolve().parents[1]
    contract = json.loads(
        (project / "config" / "delivery_regression_contract.json").read_text(
            encoding="utf-8"
        )
    )

    assert contract["schema_version"] == 1
    assert contract["layers"] == [
        "SITE",
        "BOITE",
        "PTECH",
        "IMB",
        "CABLE",
        "INFRASTRUCTURE",
        "ZPM",
        "ZNRO",
    ]
    for country, expected_total in (("Indonesia", 959), ("Morocco", 125)):
        profile = contract["countries"][country]
        assert set(profile["layer_counts"]) == set(contract["layers"])
        assert sum(profile["layer_counts"].values()) == expected_total
        assert profile["total_features"] == expected_total
    assert contract["countries"]["Indonesia"]["invariants"]["fdt_business_layer"] == "SITE"
    indonesia = contract["countries"]["Indonesia"]
    assert indonesia["layer_counts"]["IMB"] == 682
    assert indonesia["invariants"]["homepass_numeric_count"] == 679
    assert indonesia["invariants"]["homepass_named_count"] == 3
    assert indonesia["invariants"]["homepass_service_area_count"] == 43
    assert indonesia["invariants"]["homepass_service_boite_count"] == 43
    assert indonesia["invariants"]["homepass_bpe_code_count"] == 682
    assert (
        contract["countries"]["Morocco"]["invariants"]["fdt_business_layer"]
        == "SITE"
    )


def test_contract_rejects_known_conflicting_upstream_assumptions():
    project = Path(__file__).resolve().parents[1]
    contract = json.loads(
        (project / "config" / "delivery_regression_contract.json").read_text(
            encoding="utf-8"
        )
    )
    rejected = "\n".join(contract["rejected_upstream_assumptions"])

    assert "FDT/Rack" in rejected and "drawing-specific unique-root" in rejected
    assert "ZNRO" in rejected
    assert "IMM" in rejected and "unique building face" in rejected
    assert "Home Number" in rejected and "annotation-only" in rejected
