from pathlib import Path

from cad2gis.qgis_style_catalog import (
    load_legend_catalog,
    observed_legend_entries,
    resolve_qgis_filter_expression,
)


def _labels(layer, records):
    return [
        (entry["label"], entry["matching_count"])
        for entry in observed_legend_entries(layer, records)
    ]


def test_catalog_is_generic_and_covers_all_eight_layers():
    catalog_path = (
        Path(__file__).resolve().parents[1]
        / "config" / "qgis" / "telecom_legend_catalog.yaml"
    )
    text = catalog_path.read_text(encoding="utf-8").upper()
    assert "AGA-" not in text
    assert "GORONTALO" not in text
    catalog = load_legend_catalog(catalog_path)
    assert set(catalog["layers"]) == {
        "SITE", "BOITE", "PTECH", "IMB", "CABLE",
        "INFRASTRUCTURE", "ZPM", "ZNRO",
    }
    priorities = catalog["display"]["point_label_priorities"]
    assert priorities["IMB"] > priorities["BOITE"]


def test_site_keeps_fdt_as_site_in_observed_only_mode():
    assert _labels("SITE", [{"TYPE": "FDT"}]) == [("FDT / Site", 1)]
    catalog = load_legend_catalog()
    assert all(
        category["shape"] == "hexagon"
        for category in catalog["layers"]["SITE"]["categories"]
    )


def test_imb_uses_one_cartographic_class_without_erasing_source_subtype():
    records = [
        {"TYPE_BATIMENT": "IMMEUBLE"},
        {"TYPE_BATIMENT": "VILLA"},
        {"TYPE_BATIMENT": None},
    ]
    assert _labels("IMB", records) == [("Building / premise", 3)]


def test_boite_uses_type_and_installation_environment_without_guessing():
    records = [
        {"TYPE": "PBO", "MODE_POSE": "IMMEUBLE"},
        {"TYPE": "PBO", "MODE_POSE": "CHAMBRE"},
        {"TYPE": "PBO", "MODE_POSE": "ANCRAGE FACADE"},
        {"TYPE": "PBO", "MODE_POSE": None},
        {"TYPE": "BPE", "MODE_POSE": None},
        {"TYPE": "FAT", "MODE_POSE": "APPUI"},
    ]
    assert _labels("BOITE", records) == [
        ("PBO IMMEUBLE", 1),
        ("PBO CHAMBRE", 1),
        ("PBO FACADE", 1),
        ("PBO", 1),
        ("BPE", 1),
        ("FAT / pole-mounted", 1),
    ]


def test_indonesia_cable_legend_preserves_non_optical_family_and_observed_capacity():
    records = [
        {"TYPE_CABLE": "SLING_WIRE", "CAPACITE": None},
        {"TYPE_CABLE": None, "CAPACITE": 24},
        {"TYPE_CABLE": None, "CAPACITE": 36},
    ]
    assert _labels("CABLE", records) == [
        ("Sling Wire", 1),
        ("24 FO", 1),
        ("36 FO", 1),
    ]


def test_role_based_cable_legend_is_used_when_role_evidence_exists():
    records = [
        {"TYPE_CABLE": "TRANSPORT", "CAPACITE": 144},
        {"TYPE_CABLE": "DISTRIBUTION", "CAPACITE": 48},
        {"TYPE_CABLE": "DISTRIBUTION", "CAPACITE": 48},
    ]
    assert _labels("CABLE", records) == [
        ("Transport", 1),
        ("Distribution", 2),
    ]


def test_infrastructure_accepts_language_neutral_alias_values():
    records = [
        {"TYPE": "UNDERGROUND"},
        {"TYPE": "SOUTERRAIN"},
        {"TYPE": "AERIAL"},
        {"TYPE": None, "FACILITY_ROLE": "CARRIER"},
        {"TYPE": None, "SEMANTIC_STATUS": "DERIVED_CONFIRMED_ENCASEMENT"},
    ]
    assert _labels("INFRASTRUCTURE", records) == [
        ("Underground", 2),
        ("Aerial", 1),
        ("Carrier - installation type pending", 2),
    ]


def test_empty_layer_has_no_legend_entries():
    assert observed_legend_entries("PTECH", []) == []
    assert observed_legend_entries("IMB", []) == []


def test_full_catalog_mode_retains_zero_count_categories_with_actual_counts():
    entries = observed_legend_entries(
        "SITE", [{"TYPE": "FDT"}], include_empty=True,
    )
    assert [(entry["label"], entry["matching_count"]) for entry in entries] == [
        ("FDT / Site", 1),
        ("Root site / PM", 0),
        ("NRO site", 0),
        ("OLT site", 0),
        ("Other site", 0),
        ("Unknown site type", 0),
    ]


def test_empty_business_layer_keeps_its_standard_symbol_catalog():
    entries = observed_legend_entries("PTECH", [], include_empty=True)
    assert len(entries) == 6
    assert all(entry["matching_count"] == 0 for entry in entries)

    imb = observed_legend_entries("IMB", [], include_empty=True)
    assert [(entry["label"], entry["matching_count"]) for entry in imb] == [
        ("Building / premise", 0),
    ]


def test_capacity_catalog_retains_zero_classes_and_source_36_fo():
    entries = observed_legend_entries(
        "CABLE",
        [{"TYPE_CABLE": None, "CAPACITE": 36}],
        include_empty=True,
    )
    counts = {entry["label"]: entry["matching_count"] for entry in entries}
    assert counts["Sling Wire"] == 0
    assert counts["24 FO"] == 0
    assert counts["36 FO"] == 1
    assert counts["288 FO"] == 0
    assert counts["Capacity unknown"] == 0


def test_unknown_filters_are_null_safe_for_qgis_three_valued_logic():
    entries = observed_legend_entries(
        "ZPM", [{"STATUT": None}], include_empty=True,
    )
    assert entries[-1]["matching_count"] == 1
    assert entries[-1]["filter_expression"].startswith("NOT (")
    assert "coalesce(" in entries[-1]["filter_expression"]


def test_shapefile_field_alias_and_comment_evidence_resolve_for_qgis():
    expression = (
        '("TYPE_BATIMENT"=\'IMMEUBLE\') AND '
        '("SEMANTIC_STATUS"=\'DERIVED_CONFIRMED_ENCASEMENT\')'
    )
    resolved = resolve_qgis_filter_expression(
        expression,
        {"TYPE_BATIM", "COMMENT"},
        {"TYPE_BATIM": "TYPE_BATIMENT"},
        {"SEMANTIC_STATUS"},
    )
    assert '"TYPE_BATIM"=\'IMMEUBLE\'' in resolved
    assert '"COMMENT" LIKE \'%SEMANTIC_STATUS=DERIVED_CONFIRMED_ENCASEMENT%\'' in resolved
