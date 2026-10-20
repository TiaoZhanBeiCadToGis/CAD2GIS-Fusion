import json
from uuid import UUID

import pytest
from cad2gis.context import PipelineContext
from cad2gis.models import GISFeature
from cad2gis.scene.conversion_bridge import CADResource, ConversionJob
from cad2gis.scene.conversion_projection import (
    project_conversion,
    verify_projection,
    write_projection,
)
from shapely.geometry import LineString, Point


@pytest.mark.parametrize("change", ["value", "rule", "source", "removed", "added"])
def test_complete_native_field_ledger_is_required(tmp_path, change):
    from cad2gis.scene.conversion_projection import verify_cad_derivation
    from cad2gis.scene.service import SceneError

    context, request = grid_case()
    context.source_epsg = context.target_epsg = 3857
    context.stats = {}
    request = request.model_copy(update={"source_epsg": 3857, "target_epsg": 3857})
    context.gis_features[0].fixed_props = {
        "CODE": "SOURCE-CODE",
        "FIELD_EVIDENCE_JSON": json.dumps(
            [
                {
                    "field": "CODE",
                    "value": "SOURCE-CODE",
                    "raw_value": "SOURCE-CODE",
                    "decision_status": "ACCEPTED",
                    "evidence_level": "SOURCE_STRICT",
                    "rule_id": "SOURCE_CODE",
                    "confidence": 1.0,
                }
            ]
        ),
    }
    snapshot = project_conversion(context, request)
    (tmp_path / "native").mkdir()
    (tmp_path / "native" / "drawing_report.json").write_text(
        json.dumps(
            {
                "crs": {"source_epsg": 3857, "target_epsg": 3857, "detected": {}},
                "findings": [],
                "entity_inventory": {"unsupported": {}},
                "coordinate_transform": {},
            }
        ),
        encoding="utf-8",
    )
    verify_cad_derivation(snapshot, tmp_path, request)
    item = snapshot.package.evidence[0]
    if change == "value":
        item.normalized_value = "INVENTED"
    elif change == "rule":
        item.rule_version = "INVENTED"
    elif change == "source":
        item.source_entity_id = "NOT-IN-SOURCE"
    elif change == "removed":
        snapshot.package.evidence = []
    else:
        snapshot.package.evidence.append(
            item.model_copy(update={"fw_uuid": UUID(int=99999)})
        )
    with pytest.raises(SceneError) as exc:
        verify_cad_derivation(snapshot, tmp_path, request)
    assert exc.value.details["reason"] == "CONVERSION_EVIDENCE_DERIVATION_MISMATCH"


def test_fdt_ports_evidence_and_nonphysical_geometry_survive_roundtrip(tmp_path):
    context = PipelineContext(source_epsg=3857, target_epsg=3857)
    site = GISFeature(
        handle="FDT-SOURCE",
        feature_type="SITE",
        standard_code="4102011",
        geometry=Point(0, 0),
        fixed_props={
            "TYPE": "FDT",
            "CODE": "FDT-01",
            "TOPOLOGY_PORTS_WKT": "MULTIPOINT ((0 0), (0 1))",
            "SOURCE_FOOTPRINT_WKT": "POLYGON ((0 0, 0 1, 1 1, 0 0))",
        },
    )
    site.fixed_props["FIELD_EVIDENCE_JSON"] = json.dumps(
        [
            {
                "field": "CODE",
                "value": "FDT-01",
                "decision_status": "ACCEPTED",
                "evidence_level": "SOURCE_STRICT",
                "rule_id": "SOURCE_CODE",
                "source_refs": ["FDT-SOURCE"],
                "confidence": 1.0,
            }
        ]
    )
    legend = GISFeature(
        handle="LEGEND",
        feature_type="CABLE",
        standard_code="4203011",
        geometry=LineString([(10, 10), (11, 10)]),
        block_attrs_json='{"layout_role":"LEGEND"}',
    )
    context.gis_features = [site, legend]
    request = ConversionJob(
        project_uuid=UUID(int=801),
        scene_uuid=UUID(int=802),
        actor_id="designer",
        sample_kind="SYNTHETIC_TEST",
        resource=CADResource(
            source_ref="cad",
            source_id=UUID(int=803),
            dataset_id="fdt",
            path="drawing.dxf",
        ),
        source_sha256="a" * 64,
        config_digest="b" * 64,
        engine_digest="c" * 64,
        source_epsg=3857,
        target_epsg=3857,
    )
    value = project_conversion(context, request)
    assert len(value.package.objects) == 1
    assert (
        value.package.objects[0]
        .properties["native_properties"]["TOPOLOGY_PORTS_WKT"]
        .startswith("MULTIPOINT")
    )
    assert value.package.evidence[0].source_entity_id == "FDT-SOURCE"
    assert value.package.evidence[0].confirmed is False
    assert value.package.manifest.quarantine[0]["handle"] == "LEGEND"
    assert value.cad_audit.audit_status == "FAIL"
    write_projection(value, tmp_path / "roundtrip.gpkg")
    verify_projection(value, tmp_path / "roundtrip.gpkg")


def grid_case():
    context = PipelineContext(source_epsg=26192, target_epsg=4326)
    context.gis_features = [
        GISFeature(
            handle="GRID-1",
            feature_type="SITE",
            standard_code="4102011",
            geometry=Point(-9.5, 30.4),
        )
    ]
    context.stats["crs_detection"] = {
        "embedded_geodata": {
            "requires_local_grid_transform": True,
            "epsg": 26192,
            "design_point": [600000, 3000000],
            "reference_point": [100000, 300000],
        }
    }
    request = ConversionJob(
        project_uuid=UUID(int=801),
        scene_uuid=UUID(int=802),
        actor_id="designer",
        sample_kind="SYNTHETIC_TEST",
        resource=CADResource(
            source_ref="cad",
            source_id=UUID(int=803),
            dataset_id="grid",
            path="drawing.dxf",
        ),
        source_sha256="a" * 64,
        config_digest="b" * 64,
        engine_digest="c" * 64,
        source_epsg=26192,
        target_epsg=4326,
    )
    return context, request


def test_local_grid_preserves_declared_crs_and_transform_chain():
    context, request = grid_case()
    context.stats["geodata_transform"] = {
        "applied": True,
        "source_epsg": 26192,
        "method": "DXF_GEODATA_LOCAL_GRID",
        "matrix": [1, 0, 0, 1, -500000, -2700000],
    }
    value = project_conversion(context, request)
    source = value.package.manifest.sources[0]
    assert source.source_crs is None
    assert source.coordinate_space == "LOCAL_GRID"
    assert source.declared_crs == "EPSG:26192"
    assert source.geodata_transform == context.stats["geodata_transform"]
    assert source.project_crs == "EPSG:4326"


def test_local_grid_requires_actual_transform_evidence():
    import pytest
    from cad2gis.scene.service import SceneError

    context, request = grid_case()
    with pytest.raises(SceneError) as exc:
        project_conversion(context, request)
    assert exc.value.code == "CRS_REQUIRED"


def test_native_gdal_mixed_boolean_column_keeps_original_value(tmp_path):
    from cad2gis.network_postprocessor import BUSINESS_LAYER_BY_CODE
    from cad2gis.output_writer import write_gpkg_by_layer
    from cad2gis.scene.conversion_projection import verify_native_projection

    context, request = grid_case()
    context.source_epsg = context.target_epsg = 3857
    context.stats = {}
    request = request.model_copy(update={"source_epsg": 3857, "target_epsg": 3857})
    context.gis_features = [
        GISFeature(
            handle=handle,
            feature_type="SITE",
            standard_code="4102011",
            source_file="drawing.dxf",
            geometry=Point(index, 0),
            fixed_props={"SCHEMATIC_SUPPORTED": value},
        )
        for index, (handle, value) in enumerate([("BOOL", True), ("TEXT", "UNKNOWN")])
    ]
    snapshot = project_conversion(context, request)
    native = tmp_path / "native"
    (native / "gpkg").mkdir(parents=True)
    write_gpkg_by_layer(
        context.gis_features,
        str(native / "gpkg" / "drawing.gpkg"),
        crs=3857,
        layer_map=BUSINESS_LAYER_BY_CODE,
    )
    (native / "conversion_manifest.json").write_text(
        json.dumps(
            {"contract_version": "1.0", "source": {"sha256": request.source_sha256}}
        ),
        encoding="utf-8",
    )
    verify_native_projection(snapshot, tmp_path, request)


def test_native_template_comment_is_checked_as_derived_output(tmp_path):
    import pyogrio
    from cad2gis.network_postprocessor import BUSINESS_LAYER_BY_CODE
    from cad2gis.output_writer import write_gpkg_by_layer
    from cad2gis.scene.conversion_projection import verify_native_projection

    context, request = grid_case()
    context.source_epsg = context.target_epsg = 3857
    context.stats = {}
    request = request.model_copy(update={"source_epsg": 3857, "target_epsg": 3857})
    context.gis_features = [
        GISFeature(
            handle="COMMENT",
            feature_type="IMB",
            standard_code="4101011",
            source_file="drawing.dxf",
            geometry=Point(0, 0),
            fixed_props={
                "COMMENT": "",
                "LABEL_SOURCE": "SOURCE_TEXT",
                "SEMANTIC_STATUS": "REVIEW",
                "LABEL_CONFIDENCE": 0.8,
            },
        )
    ]
    snapshot = project_conversion(context, request)
    native = tmp_path / "native"
    (native / "gpkg").mkdir(parents=True)
    write_gpkg_by_layer(
        context.gis_features,
        str(native / "gpkg" / "drawing.gpkg"),
        crs=3857,
        layer_map=BUSINESS_LAYER_BY_CODE,
    )
    (native / "conversion_manifest.json").write_text(
        json.dumps(
            {"contract_version": "1.0", "source": {"sha256": request.source_sha256}}
        ),
        encoding="utf-8",
    )
    assert (
        pyogrio.read_dataframe(native / "gpkg" / "drawing.gpkg", layer="IMB")
        .iloc[0]
        .COMMENT
    )
    assert snapshot.package.objects[0].properties["native_properties"]["COMMENT"] == ""
    verify_native_projection(snapshot, tmp_path, request)


def test_projection_business_digest_is_independent_of_native_row_order():
    from cad2gis.scene.models import fingerprint

    context, request = grid_case()
    context.source_epsg = context.target_epsg = 3857
    context.stats = {}
    request = request.model_copy(update={"source_epsg": 3857, "target_epsg": 3857})
    context.gis_features = [
        GISFeature(
            handle=key,
            feature_type="SITE",
            standard_code="4102011",
            source_file="drawing.dxf",
            geometry=Point(index, 0),
            fixed_props={"CODE": key},
        )
        for index, key in enumerate(["SOURCE-A", "SOURCE-B"])
    ]
    first = project_conversion(context, request)
    context.gis_features.reverse()
    second = project_conversion(context, request)
    assert fingerprint(first) == fingerprint(second)
