import ast
from pathlib import Path
import sqlite3
import subprocess
import sys
import xml.etree.ElementTree as ET

from cad2gis.qgis_style_catalog import (
    build_portable_renderer,
    load_legend_catalog,
    renderer_rule_labels,
    validate_legend_catalog,
)
from scripts.prepare_morocco_qgis_delivery import (
    _default_qgz_name,
    _find_template_qgz,
    _observed_cable_role_capacities,
    _patch_boite_multidimensional_renderer,
    _patch_layer_multidimensional_renderer,
    _patch_official_field_metadata,
    _patch_project_datasources,
    _patch_project_xml,
)
from scripts import prepare_morocco_qgis_delivery as qgis_delivery


def test_legend_catalog_declares_all_layers_views_and_exact_capacities():
    catalog = load_legend_catalog()
    validate_legend_catalog(catalog)
    assert set(catalog["layers"]) == {
        "SITE", "BOITE", "PTECH", "IMB", "CABLE",
        "INFRASTRUCTURE", "ZPM", "ZNRO",
    }
    assert set(catalog["views"]) == {"business_network", "capacity_audit"}
    assert tuple(catalog["layers"]["CABLE"]["capacities"]) == (
        1, 4, 8, 12, 16, 24, 48, 64, 72, 96, 144, 288,
    )
    assert len(catalog["layers"]["PTECH"]["categories"]) == 6
    assert len(catalog["layers"]["ZNRO"]["categories"]) == 3


def test_business_renderers_reference_only_official_delivery_fields():
    schema_path = Path(__file__).parents[1] / "config" / "morocco_template_schema.json"
    schema = __import__("json").loads(schema_path.read_text(encoding="utf-8"))
    catalog = load_legend_catalog()
    for layer, definition in catalog["layers"].items():
        assert definition["primary_field"] in schema[layer]
        secondary = definition.get("secondary_field")
        if secondary:
            assert secondary in schema[layer]


def _template_renderer(layer):
    path = (
        Path(__file__).parents[1] / "data" / "reference" / "golden"
        / "HCA03" / "Shape" / f"{layer}.qml"
    )
    if not path.exists():
        path = (
            Path(__file__).parents[1] / "data" / "output" / "regression"
            / "morocco_full_20260824_boite_multidim_v24" / "rebuild"
            / "morocco" / "Shape" / f"{layer}.qml"
        )
    return ET.parse(path).getroot().find("renderer-v2")


def test_portable_business_renderers_use_role_first_exact_capacity_and_zero_feature_catalogs():
    cable = build_portable_renderer("CABLE", "business_network", _template_renderer("CABLE"))
    labels = renderer_rule_labels(cable)
    assert {"Transport", "Distribution", "Raccordement", "Unknown cable role"} <= set(labels)
    assert {"144 FO", "48 FO"} <= set(labels)
    assert not any(
        token in " ".join(labels).lower()
        for token in ("high capacity", "medium capacity", "access capacity")
    )

    infra = build_portable_renderer(
        "INFRASTRUCTURE", "business_network", _template_renderer("INFRASTRUCTURE")
    )
    infra_labels = renderer_rule_labels(infra)
    assert "Carrier — installation type pending" in infra_labels
    assert not any(label.startswith("Internal ") for label in infra_labels)

    zpm = build_portable_renderer("ZPM", "business_network", _template_renderer("ZPM"))
    assert any(
        label.startswith("ZPM / PM service area")
        for label in renderer_rule_labels(zpm)
    )
    ptech = build_portable_renderer("PTECH", "business_network", _template_renderer("PTECH"))
    assert "Chambre" in renderer_rule_labels(ptech)
    znro = build_portable_renderer("ZNRO", "business_network", _template_renderer("ZNRO"))
    assert any(
        label.startswith("ZNRO / NRO service area")
        for label in renderer_rule_labels(znro)
    )


def test_capacity_audit_renderer_uses_exact_values_without_role_inference():
    renderer = build_portable_renderer("CABLE", "capacity_audit", _template_renderer("CABLE"))
    labels = renderer_rule_labels(renderer)
    assert {"1 FO", "24 FO", "48 FO", "64 FO", "144 FO", "288 FO"} <= set(labels)
    xml = ET.tostring(renderer, encoding="unicode")
    assert "high capacity" not in xml
    assert "medium capacity" not in xml
    assert '&quot;CAPACITE&quot;=144' in xml or '"CAPACITE"=144' in xml
    assert '"TYPE_CABLE"=\'TRANSPORT\'' not in xml


def test_business_renderer_can_limit_capacity_children_to_observed_role_pairs():
    renderer = build_portable_renderer(
        "CABLE",
        "business_network",
        _template_renderer("CABLE"),
        observed_role_capacities={
            "TRANSPORT": {144},
            "DISTRIBUTION": {48},
            "RACCORDEMENT": set(),
        },
    )
    rules = renderer.find("rules")
    by_role = {rule.get("label"): rule for rule in rules.findall("rule")}
    assert {child.get("label") for child in by_role["Transport"].findall("rule")} == {
        "144 FO", "Other source capacity", "Capacity unknown",
    }
    assert {child.get("label") for child in by_role["Distribution"].findall("rule")} == {
        "48 FO", "Other source capacity", "Capacity unknown",
    }
    assert "1 FO" not in renderer_rule_labels(renderer)


def _field_aliases():
    path = Path(__file__).parents[1] / "scripts" / "build_qgis_project.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    assignment = next(
        node for node in tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "FIELD_ALIASES" for target in node.targets)
    )
    return ast.literal_eval(assignment.value)


def test_code_keeps_its_official_qgis_display_name():
    aliases = _field_aliases()
    assert aliases.get("CODE", "CODE") == "CODE"


def test_official_fields_keep_their_original_qgis_display_names():
    aliases = _field_aliases()
    for field in (
        "ORIGINE", "EXTREMITE", "TYPE_CABLE", "CAPACITE", "TYPE",
        "REF_PM", "CODE_INFRA",
    ):
        assert aliases.get(field, field) == field


def test_infrastructure_unknown_style_does_not_hide_cable_capacity_colors():
    catalog = load_legend_catalog()
    infra = catalog["layers"]["INFRASTRUCTURE"]["categories"]
    carrier = next(item for item in infra if item["value"] == "CONFIRMED_CARRIER_TYPE_PENDING")
    assert carrier["width"] >= 1.4
    assert carrier["opacity"] >= 0.5


def test_site_and_imb_styles_remain_point_symbols():
    path = Path(__file__).parents[1] / "scripts" / "build_qgis_project.py"
    source = path.read_text(encoding="utf-8")
    assert '"IMB_WKT="' not in source
    assert '"SITE": "hexagon"' in source
    assert '"IMB": "square"' in source


def test_boite_renderer_uses_independent_type_pose_status_and_capacity_dimensions():
    path = Path(__file__).parents[1] / "scripts" / "build_qgis_project.py"
    source = path.read_text(encoding="utf-8")
    assert "BOITE_POSE_COLORS" in source
    assert "MODE_POSE" in source
    assert "STATUT" in source
    assert "CAPACITE" in source
    assert "PropertyFillColor" in source
    assert "PropertyStrokeStyle" in source
    assert "PropertySize" in source or "setDataDefinedSize" in source
    assert "Unknown installation" in source


def test_formal_qgis_filters_use_french_template_values_not_internal_environment_values():
    catalog = load_legend_catalog()
    values = {
        item["value"]
        for item in catalog["layers"]["INFRASTRUCTURE"]["categories"]
    }
    assert {"SOUTERRAIN", "AERIEN", "IMMEUBLE", "COLONNE_MONTANTE"} <= values
    assert not {"UNDERGROUND", "AERIAL", "BUILDING"} & values


def test_portable_boite_qml_rules_are_mutually_scoped_and_keep_unknown_visible():
    qml = Path(__file__).parents[1] / "data" / "reference" / "golden" / "HCA03" / "Shape" / "BOITE.qml"
    renderer = ET.parse(qml).getroot().find("renderer-v2")
    _patch_boite_multidimensional_renderer(renderer)
    rules = renderer.find("rules").findall("rule")
    by_label = {rule.attrib.get("label"): rule.attrib.get("filter", "") for rule in rules}
    assert '"TYPE" = \'PBO\'' in by_label["PBO_IMMEUBLE"]
    assert '"MODE_POSE" = \'IMMEUBLE\'' in by_label["PBO_IMMEUBLE"]
    assert by_label["BPE"] == '"TYPE" = \'BPE\''
    assert "Unknown installation" in by_label
    assert "NOT IN" in by_label["Unknown installation"]


def test_qgis_builder_expresses_site_cable_infra_and_zpm_dimensions_without_changing_imb():
    path = Path(__file__).parents[1] / "scripts" / "build_qgis_project.py"
    source = path.read_text(encoding="utf-8")
    assert "SITE_ROLE" in source
    assert "TYPE_CABLE" in source and "CAPACITE" in source
    assert "FACILITY_ROLE" in source and "INSTALL_ENV" in source
    assert "BOUNDARY_STATUS" in source
    assert '"IMB": "square"' in source


def test_live_qgis_builder_consumes_catalog_and_does_not_bucket_cable_capacity():
    path = Path(__file__).parents[1] / "scripts" / "build_qgis_project.py"
    source = path.read_text(encoding="utf-8")
    assert "load_legend_catalog" in source
    assert "capacity_width_expression" in source
    assert 'coalesce("CAPACITE",0)>=72' not in source
    assert 'coalesce("CAPACITE",0)>=13' not in source


def test_portable_delivery_script_can_run_directly_from_project_root():
    project = Path(__file__).parents[1]
    result = subprocess.run(
        [sys.executable, str(project / "scripts" / "prepare_morocco_qgis_delivery.py"), "--help"],
        cwd=project,
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "--shape-dir" in result.stdout


def test_portable_delivery_reads_observed_cable_role_capacity_pairs(tmp_path):
    gpkg = tmp_path / "sample.gpkg"
    with sqlite3.connect(gpkg) as connection:
        connection.execute('CREATE TABLE "CABLE" ("TYPE_CABLE" TEXT, "CAPACITE" INTEGER)')
        connection.executemany(
            'INSERT INTO "CABLE" VALUES (?, ?)',
            [("TRANSPORT", 144), ("TRANSPORT", 144), ("DISTRIBUTION", 48)],
        )
    assert _observed_cable_role_capacities(gpkg) == {
        "TRANSPORT": {144}, "DISTRIBUTION": {48}, "RACCORDEMENT": set(),
    }


def test_portable_qml_adds_multidimensional_rules_and_unknown_for_four_layers():
    shape = Path(__file__).parents[1] / "data" / "output" / "regression" / "morocco_full_20260824_boite_multidim_v24" / "rebuild" / "morocco" / "Shape"
    expected = {
        "SITE": {"Root site / PM", "Unknown site type"},
        "CABLE": {"Transport", "144 FO", "Unknown cable role"},
        "INFRASTRUCTURE": {"Carrier — installation type pending", "Unknown infrastructure"},
        "ZPM": {
            "ZPM / PM service area — deployed",
            "ZPM / PM service area — status pending",
        },
    }
    for layer, labels in expected.items():
        renderer = ET.parse(shape / f"{layer}.qml").getroot().find("renderer-v2")
        _patch_layer_multidimensional_renderer(layer, renderer)
        actual = {rule.get("label") for rule in renderer.findall(".//rule")}
        assert labels <= actual
    cable_renderer = ET.parse(shape / "CABLE.qml").getroot().find("renderer-v2")
    _patch_layer_multidimensional_renderer("CABLE", cable_renderer)
    expressions = " ".join(rule.get("filter", "") for rule in cable_renderer.findall("./rules/rule"))
    assert "TYPE_CABLE" in expressions
    all_expressions = " ".join(rule.get("filter", "") for rule in cable_renderer.findall(".//rule"))
    assert "CAPACITE" in all_expressions
    assert "high capacity" not in ET.tostring(cable_renderer, encoding="unicode")


def test_portable_project_can_use_relative_extended_gpkg_without_touching_basemap():
    root = ET.fromstring("""
    <qgis><projectlayers>
      <maplayer><datasource>./SITE.shp</datasource><layername>SITE</layername></maplayer>
      <maplayer><datasource>type=xyz&amp;url=https://tile.example/{z}</datasource><layername>Basemap</layername></maplayer>
    </projectlayers></qgis>
    """)
    _patch_project_datasources(root, "aga.gpkg")
    layers = {item.findtext("layername"): item.findtext("datasource") for item in root.findall("./projectlayers/maplayer")}
    assert layers["SITE"] == "../gpkg/aga.gpkg|layername=SITE"
    assert layers["Basemap"].startswith("type=xyz")


def test_portable_project_removes_internal_fields_and_friendly_aliases():
    root = ET.fromstring("""
    <qgis><projectlayers><maplayer>
      <layername>CABLE</layername>
      <fieldConfiguration>
        <field name="CODE"/><field name="ORIGINE"/><field name="FIELD_PROVENANCE"/>
      </fieldConfiguration>
      <aliases>
        <alias field="CODE" name="Asset ID" index="0"/>
        <alias field="ORIGINE" name="From Asset" index="1"/>
        <alias field="FIELD_PROVENANCE" name="FIELD_PROVENANCE" index="2"/>
      </aliases>
    </maplayer></projectlayers></qgis>
    """)

    _patch_official_field_metadata(root, {"CABLE": ["CODE", "ORIGINE"]})

    map_layer = root.find("./projectlayers/maplayer")
    assert [node.get("name") for node in map_layer.findall("./fieldConfiguration/field")] == [
        "CODE", "ORIGINE",
    ]
    assert {
        node.get("field"): node.get("name")
        for node in map_layer.findall("./aliases/alias")
    } == {"CODE": "CODE", "ORIGINE": "ORIGINE"}


def test_portable_project_discovers_single_versioned_template_qgz(tmp_path):
    candidate = tmp_path / "AGA_Morocco_v27.qgz"
    candidate.touch()

    assert _find_template_qgz(tmp_path) == candidate


def test_portable_project_uses_formal_project_code_for_title_and_default_name(tmp_path):
    gpkg = tmp_path / "AGA-ALB-TR2.gpkg"
    xml = _patch_project_xml(
        "<qgis><title>old candidate title</title><projectlayers /></qgis>",
        {},
        gpkg.name,
    )

    assert "AGA-ALB-TR2 — Morocco FTTH Delivery" in xml
    assert "candidate" not in xml.lower()
    assert _default_qgz_name(gpkg) == "AGA-ALB-TR2.qgz"


def test_portable_project_enables_feature_counts_for_all_eight_business_layers():
    root = ET.fromstring(
        "<qgis><layer-tree-group>"
        + "".join(
            f'<layer-tree-layer name="{layer}"><customproperties><Option /></customproperties></layer-tree-layer>'
            for layer in (
                "SITE", "BOITE", "PTECH", "IMB", "CABLE",
                "INFRASTRUCTURE", "ZPM", "ZNRO",
            )
        )
        + '<layer-tree-layer name="OpenStreetMap"><customproperties><Option /></customproperties></layer-tree-layer>'
        + "</layer-tree-group></qgis>"
    )

    patch_counts = getattr(qgis_delivery, "_patch_layer_tree_feature_counts", None)
    assert patch_counts is not None
    patch_counts(root)

    for layer_node in root.findall(".//layer-tree-layer"):
        option = layer_node.find(
            "./customproperties/Option/Option[@name='showFeatureCount']"
        )
        if layer_node.get("name") in {
            "SITE", "BOITE", "PTECH", "IMB", "CABLE",
            "INFRASTRUCTURE", "ZPM", "ZNRO",
        }:
            assert option is not None
            assert option.get("type") == "bool"
            assert option.get("value") == "true"
        else:
            assert option is None
