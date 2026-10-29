from pathlib import Path

import pytest

import cad2gis.qgis_style_catalog as style_catalog

from cad2gis.qgis_style_catalog import (
    load_legend_catalog,
    observed_legend_entries,
    point_label_expression,
    point_label_minimum_scale,
    point_label_show_expression,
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
    catalog = load_legend_catalog()
    assert catalog["layers"]["IMB"]["categories"][0]["size"] <= 2.5


def test_imb_review_gate_does_not_treat_all_unverified_candidates_as_anomalies():
    normal_candidate = {
        "BPE_CODE": "PBO-IDN-001",
        "SEMANTIC_STATUS": "DERIVED_CANDIDATE",
        "HUMAN_VERIFICATION_STATUS": "NOT_VERIFIED",
        "SERVICE_RELATION_STATUS": "UNIQUE_CANDIDATE",
    }

    assert not style_catalog.imb_requires_review(normal_candidate)
    assert style_catalog.imb_requires_review({
        **normal_candidate,
        "SERVICE_RELATION_STATUS": "PENDING_REVIEW",
    })
    assert style_catalog.imb_requires_review({
        **normal_candidate,
        "BUILDING_RELATION_STATUS": "PENDING_REVIEW",
    })
    assert style_catalog.imb_requires_review({
        **normal_candidate,
        "SEMANTIC_STATUS": "SOURCE_LABEL_RELATION_UNRESOLVED",
    })
    assert style_catalog.imb_requires_review({
        **normal_candidate,
        "REVIEW_STATUS": "PENDING",
    })
    assert style_catalog.imb_requires_review({
        **normal_candidate,
        "BPE_CODE": "",
    })


def test_imb_review_expression_uses_one_compact_comment_token_and_bpe_fallback():
    expression = style_catalog.imb_review_filter_expression(
        {"BPE_CODE", "COMMENT"},
    )

    assert '"COMMENT" LIKE \'%IMB_REVIEW=PENDING%\'' in expression
    assert 'coalesce(trim(to_string("BPE_CODE")),\'\')=\'\'' in expression
    assert "HUMAN_VERIFICATION_STATUS" not in expression


def test_imb_anomaly_symbol_properties_keep_one_base_symbol_and_emphasize_only_review():
    properties = style_catalog.imb_anomaly_symbol_properties(
        '("COMMENT" LIKE \'%IMB_REVIEW=PENDING%\')',
        {
            "size": 2.4,
            "outline_color": "#FFFFFF",
            "outline_width": 0.45,
        },
        {
            "size": 3.6,
            "outline_color": "#E53935",
            "outline_width": 0.90,
        },
    )

    assert properties == {
        "size": (
            'if((("COMMENT" LIKE \'%IMB_REVIEW=PENDING%\')),3.6,2.4)'
        ),
        "outline_color": (
            'if((("COMMENT" LIKE \'%IMB_REVIEW=PENDING%\')),'
            "'#E53935','#FFFFFF')"
        ),
        "outline_width": (
            'if((("COMMENT" LIKE \'%IMB_REVIEW=PENDING%\')),0.9,0.45)'
        ),
    }


def test_imb_source_labels_are_not_hidden_by_total_project_feature_count():
    sparse = point_label_show_expression("IMB", 17, "DISPLAY_LABEL")
    dense = point_label_show_expression("IMB", 682, "DISPLAY_LABEL")

    assert "@map_scale" not in sparse
    assert 'coalesce("DISPLAY_LABEL",\'\') <> \'\'' in dense
    assert point_label_minimum_scale("IMB", 17) == 0.0
    # Lamteh-main has 423 source labels. Even an isolated visible premise
    # must remain eligible beyond 1:2500; PAL still handles actual collisions.
    assert point_label_minimum_scale("IMB", 423) == 0.0
    assert point_label_minimum_scale("IMB", 682) == 0.0
    assert point_label_minimum_scale("BOITE", 682) == 0.0


@pytest.mark.parametrize("feature_count", [126, 423, 682])
def test_shapefile_imb_labels_keep_source_names_at_every_project_size(feature_count):
    # Kletek: 126 nonempty NOM_BATIMENT values (e.g. 4BE = NN-1) and no
    # formal CODE. Lamteh-main: 39 numbers + 384 named premises, no CODE.
    expression = point_label_expression(
        "IMB",
        feature_count,
        {"CODE", "NUMERO_VOI", "NOM_BATIME"},
        {
            "NUMERO_VOI": "NUMERO_VOIE",
            "NOM_BATIME": "NOM_BATIMENT",
        },
    )

    assert expression.startswith("CASE")
    assert 'to_string("NUMERO_VOI")' in expression
    assert '"NOM_BATIME"' in expression
    assert expression.endswith('ELSE "CODE" END')
    show = point_label_show_expression("IMB", feature_count, expression)
    assert "coalesce((CASE" in show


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
        ("IMMEUBLE", 1),
        ("CHAMBRE", 1),
        ("FACADE", 1),
        ("Placement pending", 1),
        ("BPE", 1),
        ("Pole-mounted", 1),
    ]


def test_boite_full_catalog_keeps_zero_count_children_in_nested_groups():
    entries = observed_legend_entries(
        "BOITE",
        [
            {"TYPE": "PBO", "MODE_POSE": "IMMEUBLE"},
            {"TYPE": "PBO", "MODE_POSE": None},
            {"TYPE": "BPE", "MODE_POSE": None},
        ],
        include_empty=True,
    )

    assert [
        (entry["label"], entry["matching_count"], entry.get("parent_label"))
        for entry in entries
    ] == [
        ("IMMEUBLE", 1, "PBO"),
        ("CHAMBRE", 0, "PBO"),
        ("FACADE", 0, "PBO"),
        ("APPUI", 0, "PBO"),
        ("NICHE", 0, "PBO"),
        ("Placement pending", 1, "PBO"),
        ("BPE", 1, None),
        ("Pole-mounted", 0, "FAT"),
        ("Placement pending", 0, "FAT"),
        ("Unknown BOITE type", 0, None),
    ]


def test_indonesia_cable_legend_preserves_non_optical_family_and_observed_capacity():
    records = [
        {"TYPE_CABLE": "SLING_WIRE", "CAPACITE": None},
        {"TYPE_CABLE": None, "CAPACITE": 24},
        {"TYPE_CABLE": None, "CAPACITE": 36},
    ]
    entries = observed_legend_entries("CABLE", records, include_empty=True)

    assert [
        (
            entry["label"], entry["matching_count"],
            entry.get("parent_label"), entry.get("is_parent", False),
        )
        for entry in entries
    ] == [
        ("Transport", 0, None, True),
        ("Distribution", 0, None, True),
        ("Raccordement", 0, None, True),
        ("Unknown cable role", 3, None, True),
        ("Sling Wire", 1, "Unknown cable role", False),
        ("24 FO", 1, "Unknown cable role", False),
        ("36 FO", 1, "Unknown cable role", False),
    ]


def test_role_based_cable_legend_is_used_when_role_evidence_exists():
    records = [
        {"TYPE_CABLE": "TRANSPORT", "CAPACITE": 144},
        {"TYPE_CABLE": "DISTRIBUTION", "CAPACITE": 48},
        {"TYPE_CABLE": "DISTRIBUTION", "CAPACITE": 48},
    ]
    entries = observed_legend_entries("CABLE", records, include_empty=True)

    assert [
        (
            entry["label"], entry["matching_count"],
            entry.get("parent_label"), entry.get("is_parent", False),
        )
        for entry in entries
    ] == [
        ("Transport", 1, None, True),
        ("Distribution", 2, None, True),
        ("Raccordement", 0, None, True),
        ("Unknown cable role", 0, None, True),
        ("144 FO", 1, "Transport", False),
        ("48 FO", 2, "Distribution", False),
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


def test_cable_child_catalog_keeps_only_observed_subclasses():
    entries = observed_legend_entries(
        "CABLE",
        [{"TYPE_CABLE": None, "CAPACITE": 36}],
        include_empty=True,
    )
    assert [
        (entry["label"], entry["matching_count"], entry.get("parent_label"))
        for entry in entries
    ] == [
        ("Transport", 0, None),
        ("Distribution", 0, None),
        ("Raccordement", 0, None),
        ("Unknown cable role", 1, None),
        ("36 FO", 1, "Unknown cable role"),
    ]


def test_unknown_filters_are_null_safe_for_qgis_three_valued_logic():
    entries = observed_legend_entries(
        "ZPM", [{"STATUT": None}], include_empty=True,
    )
    assert entries[-1]["matching_count"] == 1
    assert entries[-1]["filter_expression"].startswith("NOT (")
    assert "coalesce(" in entries[-1]["filter_expression"]


def test_pending_zone_styles_remain_distinct_and_readable():
    catalog = load_legend_catalog()
    zpm = catalog["layers"]["ZPM"]["categories"][-1]
    znro = catalog["layers"]["ZNRO"]["categories"][-1]

    assert zpm["fill_opacity"] >= 0.20
    assert znro["fill_opacity"] >= 0.12
    assert znro["outline_width"] > zpm["outline_width"]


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
