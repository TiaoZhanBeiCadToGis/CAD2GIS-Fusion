from __future__ import annotations

import json
from pathlib import Path
import xml.etree.ElementTree as ET
import zipfile

import pandas as pd
import pytest

from scripts.validate_current_deliveries import validate_indonesia_cable_frames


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
    for country, expected_total in (("Indonesia", 963), ("Morocco", 125)):
        profile = contract["countries"][country]
        assert set(profile["layer_counts"]) == set(contract["layers"])
        assert sum(profile["layer_counts"].values()) == expected_total
        assert profile["total_features"] == expected_total
    assert contract["countries"]["Indonesia"]["invariants"]["fdt_business_layer"] == "SITE"
    indonesia = contract["countries"]["Indonesia"]
    assert indonesia["layer_counts"]["IMB"] == 682
    assert indonesia["layer_counts"]["CABLE"] == 26
    assert indonesia["layer_counts"]["INFRASTRUCTURE"] == 41
    assert indonesia["invariants"]["formal_optical_cable_count"] == 26
    assert indonesia["invariants"]["formal_cable_role_counts"] == {
        "DISTRIBUTION": 26,
    }
    assert indonesia["invariants"]["sling_wire_infrastructure_count"] == 25
    assert indonesia["invariants"]["cable_review_counts"] == {
        "assembly": 18,
        "delivery": 4,
    }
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


def test_indonesia_cable_validator_requires_formal_optical_assets_and_sling_in_infrastructure():
    cable = pd.DataFrame(
        [{
            "CODE": "CDI-IDN-GOR-DMPH-1.010.A01",
            "NOM": "CDI-IDN-GOR-DMPH-1.010.A01",
            "ORIGINE": "FDT-01",
            "EXTREMITE": "DMPH-1.010.A01",
            "TYPE_CABLE": "DISTRIBUTION",
            "REF_PM": "FDT-01",
            "CAPACITE": 48,
            "NB_FIBRE_UTIL": None,
            "NB_FIBRE_DISP": None,
            "SOURCE_CABLE_HANDLES": '["13546"]',
        }]
    )
    infrastructure = pd.DataFrame(
        [{
            "CODE": None,
            "NOM": None,
            "TYPE": "AERIEN",
            "SOURCE_SUBTYPE": "SLING_WIRE",
            "TOPOLOGY_ROLE": "PHYSICAL_SUPPORT",
        }]
    )
    site = pd.DataFrame([{"CODE": "FDT-01"}])
    boite = pd.DataFrame([{"CODE": "DMPH-1.010.A01"}])
    imb = pd.DataFrame(columns=["CODE"])
    expected = {
        "formal_optical_cable_count": 1,
        "formal_cable_role_counts": {"DISTRIBUTION": 1},
        "sling_wire_infrastructure_count": 1,
    }

    result = validate_indonesia_cable_frames(
        cable, infrastructure, site, boite, imb, expected
    )
    assert result["formal_optical_cable"] == 1
    assert result["sling_wire_infrastructure"] == 1

    bad = cable.copy()
    bad.loc[0, "REF_PM"] = "DMPH-1.010"
    with pytest.raises(AssertionError, match="REF_PM"):
        validate_indonesia_cable_frames(
            bad, infrastructure, site, boite, imb, expected
        )


def test_final_business_qml_uses_standard_field_names_without_display_aliases():
    """两国正式 QML/QGZ 都必须显示标准字段名，不得继承英文别名。"""
    project = Path(__file__).resolve().parents[1]
    business_layers = {
        "SITE", "BOITE", "PTECH", "IMB", "CABLE",
        "INFRASTRUCTURE", "ZPM", "ZNRO",
    }
    nonempty_aliases = []
    for country in ("Morocco", "Indonesia"):
        shape_dir = project / "data" / "output" / "final" / country / "Shape"
        qml_paths = sorted(shape_dir.glob("*.qml"))
        assert {path.stem for path in qml_paths} == business_layers

        for qml_path in qml_paths:
            root = ET.parse(qml_path).getroot()
            for alias in root.findall(".//aliases/alias"):
                if (alias.get("name") or "").strip():
                    nonempty_aliases.append(
                        (country, "QML", qml_path.stem,
                         alias.get("field"), alias.get("name"))
                    )

        qgz_paths = sorted(shape_dir.glob("*.qgz"))
        assert len(qgz_paths) == 1
        with zipfile.ZipFile(qgz_paths[0]) as archive:
            qgs_names = [name for name in archive.namelist() if name.endswith(".qgs")]
            assert len(qgs_names) == 1
            root = ET.fromstring(archive.read(qgs_names[0]))
        for maplayer in root.findall(".//projectlayers/maplayer"):
            layer_name = (maplayer.findtext("layername") or "").strip()
            if layer_name not in business_layers:
                continue
            for alias in maplayer.findall(".//aliases/alias"):
                if (alias.get("name") or "").strip():
                    nonempty_aliases.append(
                        (country, "QGZ", layer_name,
                         alias.get("field"), alias.get("name"))
                    )

    assert nonempty_aliases == []
