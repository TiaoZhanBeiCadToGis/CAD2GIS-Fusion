import hashlib
import json
from uuid import UUID, uuid4

import geopandas as gpd
import pytest
from cad2gis.commands import IdentityBindings, RealCommandProvider
from cad2gis.commands.real import SnapshotError
from cad2gis.commands.v1_2 import CommandRequestV1_2
from cad2gis.scene.models import EIGHT_LAYERS
from shapely.geometry import LineString, Point, box
from tests.design.test_input_package import _manifest
from tests.scene.test_local_scene import tree_hashes

PROJECT = UUID(int=401)


def fixture(root, *, rename=False, nonphysical=False, duplicate=False):
    root.mkdir()
    formal = root / "formal.gpkg"
    audit = root / "audit.gpkg"
    for layer in EIGHT_LAYERS:
        geom = (
            LineString([(0, 0), (1, 0)])
            if layer in {"CABLE", "INFRASTRUCTURE"}
            else box(0, 0, 2, 2)
            if layer in {"ZPM", "ZNRO"}
            else Point(0, 0)
        )
        code = ("RENAMED-" if rename else "CODE-") + layer
        values = {
            "CODE": [code],
            "TYPE": ["FDT" if layer == "SITE" else layer],
            "vendor": ["FUTURE_VALUE"],
        }
        gpd.GeoDataFrame(values, geometry=[geom], crs="EPSG:3857").to_file(
            formal, layer=layer, driver="GPKG"
        )
        values.update(
            {
                "HANDLE": ["CAD-" + layer],
                "BLOCK_ATTRS": [
                    json.dumps(
                        {
                            "layout_role": "LEGEND"
                            if nonphysical and layer == "CABLE"
                            else "PHYSICAL"
                        }
                    )
                ],
                "FIELD_EVIDENCE_JSON": [
                    json.dumps(
                        [
                            {
                                "field": "CODE",
                                "value": code,
                                "evidence_level": "SOURCE_STRICT",
                                "source_type": "BLOCK",
                                "rule_id": "SOURCE_CODE",
                                "source_refs": ["CAD-" + layer],
                                "confidence": 1.0,
                                "scope": "drawing",
                                "decision_status": "ACCEPTED",
                            }
                        ]
                    )
                ],
            }
        )
        if layer == "SITE":
            values["FDT_SOURCE_PORTS_JSON"] = ["[[0,0],[0,1]]"]
            values["FDT_SOURCE_FOOTPRINT_WKT"] = [box(-1, -1, 1, 1).wkt]
        frame = gpd.GeoDataFrame(values, geometry=[geom], crs="EPSG:3857")
        if duplicate and layer == "CABLE":
            import pandas as pd

            frame = gpd.GeoDataFrame(
                pd.concat([frame, frame], ignore_index=True), crs=frame.crs
            )
        frame.to_file(audit, layer=layer, driver="GPKG")
    source = root / "source.dwg"
    source.write_bytes(b"SYNTHETIC CAD PLACEHOLDER, NOT A DRAWING")
    report = root / "report.json"
    report.write_text(
        json.dumps(
            {
                "entity_inventory": {"unsupported": {"PROXY": 1}},
                "spatial_partition": {
                    "regions": [{"role": "PHYSICAL", "confidence": 0.9}]
                },
                "findings": [],
                "future_extension": {"keep": True},
            }
        ),
        encoding="utf-8",
    )
    rows = [
        {
            "role": role,
            "path": path.name,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest().upper(),
            "size_bytes": path.stat().st_size,
        }
        for role, path in (
            ("GPKG", formal),
            ("AUDIT_GPKG", audit),
            ("REPORT", report),
            ("SOURCE_DWG", source),
        )
    ]
    manifest = _manifest(
        layer_counts={x: 1 for x in EIGHT_LAYERS},
        absence_reasons={},
        files=rows,
        evidence_package_ref=["audit.gpkg", "report.json"],
        source_file_hash=rows[-1]["sha256"],
        source_crs="EPSG:3857",
        output_crs="EPSG:3857",
    )
    path = root / "manifest.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    return path


def load(path):
    try:
        from cad2gis.commands.adapters.conversion import read_frozen_conversion_snapshot
    except ImportError:
        pytest.fail("frozen CAD conversion read bridge missing")
    return read_frozen_conversion_snapshot(
        path,
        IdentityBindings(PROJECT, "drawing-fixture"),
        resource_root=path.parent,
        sample_kind="SYNTHETIC_TEST",
        input_role="EXISTING_NETWORK_REVIEW",
        crs_confirmed=False,
        scratch_root=path.parent.parent / "scratch",
    )


def provider(path):
    return RealCommandProvider(
        lambda: load(path),
        actor_id="designer",
        allowed_channel="SCRIPT",
        contract_version="1.2",
    )


def ask(value, command):
    return value.request(
        CommandRequestV1_2(
            request_id=uuid4(),
            command_id=command,
            actor_id="designer",
            channel="SCRIPT",
            context=value.context(),
        )
    )


def test_conversion_reads_keep_eight_layers_field_evidence_ports_and_unknowns(tmp_path):
    path = fixture(tmp_path / "source")
    before = tree_hashes(path.parent)
    snapshot = load(path)
    assert {x.object_type for x in snapshot.package.objects} == set(EIGHT_LAYERS)
    assert all(x.state == "DERIVED" for x in snapshot.package.objects)
    site = next(x for x in snapshot.package.objects if x.object_type == "SITE")
    assert (
        site.properties["audit_properties"]["FDT_SOURCE_PORTS_JSON"] == "[[0,0],[0,1]]"
    )
    assert site.properties["formal_properties"]["vendor"] == "FUTURE_VALUE"
    assert any(
        x.object_uuid == site.fw_uuid and x.field_name == "CODE"
        for x in snapshot.package.evidence
    )
    result = ask(provider(path), "cad.audit")
    assert (
        result.status == "SUCCEEDED" and result.data["audit_status"] == "UNVERIFIABLE"
    )
    assert result.data["physical_partition_confirmed"] is False
    assert "DWG_DXF_FIDELITY_NOT_EVALUATED" in result.data["losses"]
    assert "CONVERTER_VERSION_NOT_RECORDED" in result.data["losses"]
    mapping = ask(provider(path), "mapping.inspect")
    assert mapping.status == "SUCCEEDED" and len(mapping.data["items"]) == 8
    assert tree_hashes(path.parent) == before


def test_code_rename_does_not_change_cad_handle_identity(tmp_path):
    a = load(fixture(tmp_path / "a"))
    b = load(fixture(tmp_path / "b", rename=True))
    assert {x.object_type: x.fw_uuid for x in a.package.objects} == {
        x.object_type: x.fw_uuid for x in b.package.objects
    }
    assert {x.code for x in a.package.objects} != {x.code for x in b.package.objects}


def test_nonphysical_legend_geometry_is_quarantined_and_blocks_mapping(tmp_path):
    path = fixture(tmp_path / "source", nonphysical=True)
    snapshot = load(path)
    assert "CABLE" not in {x.object_type for x in snapshot.package.objects}
    result = ask(provider(path), "cad.audit")
    assert result.data["audit_status"] == "FAIL"
    assert any(
        x.startswith("NON_PHYSICAL_BUSINESS_RECORD") for x in result.data["losses"]
    )
    assert snapshot.package.manifest.quarantined_records[0]["handle"] == "CAD-CABLE"


def test_duplicate_handles_and_changed_frozen_bytes_are_refused(tmp_path):
    with pytest.raises(SnapshotError):
        load(fixture(tmp_path / "duplicate", duplicate=True))
    path = fixture(tmp_path / "changed")
    with (path.parent / "audit.gpkg").open("ab") as stream:
        stream.write(b"changed")
    with pytest.raises(SnapshotError) as exc:
        load(path)
    assert str(path.parent) not in exc.value.error.model_dump_json()


def test_unknown_crs_stays_unconfirmed_and_conversion_preview_is_unavailable(tmp_path):
    path = fixture(tmp_path / "source")
    value = provider(path)
    assert not load(path).package.manifest.crs_confirmed
    assert ask(value, "design.check_readiness").data["ready"] is False
    assert "conversion.preview" not in {x.command_id for x in value.describe()}
    assert (
        value.preview(
            CommandRequestV1_2(
                request_id=uuid4(),
                command_id="conversion.preview",
                actor_id="designer",
                channel="SCRIPT",
                context=value.context(),
            )
        ).error.code
        == "CAPABILITY_UNAVAILABLE"
    )


def test_formal_geometry_different_from_audit_is_visible_and_blocks_mapping(tmp_path):
    path = fixture(tmp_path / "source")
    frame = gpd.read_file(path.parent / "formal.gpkg", layer="SITE")
    frame.geometry = [box(0, 0, 1, 1)]
    frame.to_file(path.parent / "formal.gpkg", layer="SITE", driver="GPKG")
    record = json.loads(path.read_text(encoding="utf-8"))
    for item in record["files"]:
        if item["role"] == "GPKG":
            source = path.parent / item["path"]
            item.update(
                sha256=hashlib.sha256(source.read_bytes()).hexdigest().upper(),
                size_bytes=source.stat().st_size,
            )
    path.write_text(json.dumps(record), encoding="utf-8")
    value = load(path)
    assert value.mapping_status == "FAIL"
    site = next(x for x in value.package.objects if x.object_type == "SITE")
    assert site.properties["audit_geometry"]["type"] == "Point"
    assert any(
        x.rule_id == "AUDIT_FORMAL_GEOMETRY_MISMATCH" and site.fw_uuid in x.object_uuids
        for x in value.package.issues
    )
