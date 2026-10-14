import hashlib
import json
from uuid import UUID

import geopandas as gpd
import pytest
from cad2gis.commands.bindings import IdentityBindings
from cad2gis.commands.real import RealCommandProvider, SnapshotError
from shapely.geometry import Point
from tests.commands.test_real_read_provider import request


def api():
    try:
        from cad2gis.commands.adapters.survey import read_public_survey_snapshot
    except ImportError:
        pytest.fail("G1 public survey adapter is not implemented")
    return read_public_survey_snapshot


def write_input(
    root, *, code="IMB-1", bpe_code=None, bpe_column="BPE_CODE", assumed=False
):
    root.mkdir()
    frame = gpd.GeoDataFrame(
        {
            "CODE": [code],
            bpe_column: [bpe_code],
            "NB_LOC_RES": [8],
            "NB_LOC_PRO": [0],
            "NB_LOC_TOT": [8],
        },
        geometry=[Point(1, 2)],
        crs="EPSG:4326",
    )
    frame.to_file(root / "survey.gpkg", layer="IMB", driver="GPKG")
    from cad2gis.scene.models import EIGHT_LAYERS

    for layer in EIGHT_LAYERS:
        if layer != "IMB":
            frame.iloc[:0].to_file(root / "survey.gpkg", layer=layer, driver="GPKG")
    (root / "evidence.jsonl").write_text(
        json.dumps(
            {
                "layer": "IMB",
                "object_code": code,
                "field": "NB_LOC_TOT",
                "rule_id": "SOURCE",
                "source_ref": "survey",
                "status": "SOURCE",
                "visibility": "PUBLIC",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    records = []
    for name, role in [
        ("survey.gpkg", "PUBLIC_GIS"),
        ("evidence.jsonl", "PUBLIC_EVIDENCE"),
    ]:
        p = root / name
        records.append(
            {
                "path": name,
                "role": role,
                "sha256": hashlib.sha256(p.read_bytes()).hexdigest().upper(),
                "size": p.stat().st_size,
            }
        )
    if assumed:
        p = root / "transformations.json"
        p.write_text(
            json.dumps(
                [
                    {
                        "layer": "IMB",
                        "object_code": code,
                        "operation": "RETAIN_SOURCE_RESOURCE_TEST_ASSUMPTION",
                    }
                ]
            ),
            encoding="utf-8",
        )
        records.append(
            {
                "path": p.name,
                "role": "PUBLIC_TRANSFORMATIONS",
                "sha256": hashlib.sha256(p.read_bytes()).hexdigest().upper(),
                "size": p.stat().st_size,
            }
        )
    (root / "manifest.json").write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "scenario_id": "survey-v1",
                "profile_id": "test",
                "semantic_digest": "a" * 64,
                "files": records,
            }
        ),
        encoding="utf-8",
    )
    return root / "manifest.json"


def load(path, bindings=None):
    return api()(
        path,
        bindings or IdentityBindings(UUID(int=123), "assigned-dataset"),
        sample_kind="SYNTHETIC_TEST",
        ruleset_version="research-v1",
        crs_confirmed=True,
    )


def file_hashes(root):
    return {
        p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in root.rglob("*")
        if p.is_file()
    }


def test_public_adapter_reads_actual_gpkg_evidence_and_preserves_files(tmp_path):
    path = write_input(tmp_path / "input")
    before = file_hashes(tmp_path)
    snapshot = load(path)
    assert len(snapshot.package.objects) == 1
    obj = snapshot.package.objects[0]
    assert obj.code == "IMB-1"
    assert obj.geometry.coordinates == [1.0, 2.0]
    assert obj.properties["NB_LOC_TOT"] == 8
    assert obj.evidence_uuids
    assert snapshot.package.evidence[0].object_uuid == obj.fw_uuid
    assert snapshot.package.manifest.sample_kind == "SYNTHETIC_TEST"
    p = RealCommandProvider(
        lambda: load(path), allowed_channel="SCRIPT", actor_id="designer"
    )
    assert p.request(request(p, "selection.inspect")).status == "SUCCEEDED"
    assert p.request(request(p, "design.check_readiness")).data["ready"] is False
    assert file_hashes(tmp_path) == before


def test_qgis_agent_and_script_share_real_source_uuid_and_summary(tmp_path):
    path = write_input(tmp_path / "input")
    bindings = IdentityBindings(UUID(int=123), "shared-dataset")
    outputs = []
    contexts = []
    for channel in ("QGIS", "AGENT", "SCRIPT"):
        provider = RealCommandProvider(
            lambda: load(path, bindings), allowed_channel=channel, actor_id="designer"
        )
        contexts.append(provider.context().to_record())
        result = provider.request(
            request(provider, "selection.inspect", channel=channel)
        )
        assert result.status == "SUCCEEDED"
        outputs.append(result.data)
    assert outputs[0] == outputs[1] == outputs[2]
    assert contexts[0] == contexts[1] == contexts[2]


def test_code_rename_and_package_move_preserve_source_uuid(tmp_path):
    bindings = IdentityBindings(UUID(int=123), "assigned-dataset")
    first = load(write_input(tmp_path / "input-a", code="OLD-CODE"), bindings)
    second = load(write_input(tmp_path / "input-b", code="NEW-CODE"), bindings)
    assert first.package.objects[0].fw_uuid == second.package.objects[0].fw_uuid
    assert first.package.objects[0].code != second.package.objects[0].code
    assert first.context().scene_fingerprint != second.context().scene_fingerprint


def test_missing_or_corrupted_payload_is_rejected(tmp_path):
    path = write_input(tmp_path / "input")
    (path.parent / "evidence.jsonl").write_text("corrupted", encoding="utf-8")
    with pytest.raises(SnapshotError):
        load(path)


def test_valid_hash_with_malformed_gpkg_returns_safe_command_failure(tmp_path):
    path = write_input(tmp_path / "input")
    provider = RealCommandProvider(
        lambda: load(path), allowed_channel="SCRIPT", actor_id="designer"
    )
    context = provider.context()
    gis = path.parent / "survey.gpkg"
    gis.write_bytes(b"invalid GeoPackage with a valid recorded hash")
    manifest = json.loads(path.read_text(encoding="utf-8"))
    record = next(x for x in manifest["files"] if x["role"] == "PUBLIC_GIS")
    record.update(
        sha256=hashlib.sha256(gis.read_bytes()).hexdigest().upper(),
        size=gis.stat().st_size,
    )
    path.write_text(json.dumps(manifest), encoding="utf-8")
    result = provider.request(request(provider, "selection.inspect", context=context))
    assert result.status == "FAILED"
    assert result.error.code == "INVALID_REQUEST"
    assert str(path.parent) not in json.dumps(result.to_record())


def test_hidden_assignment_is_rejected_even_with_valid_hashes(tmp_path):
    path = write_input(tmp_path / "input", bpe_code="HIDDEN-ANSWER")
    with pytest.raises(SnapshotError) as exc:
        load(path)
    assert exc.value.error.code == "INVALID_REQUEST"
    assert exc.value.error.details["reason"] == "PUBLIC_TRUTH_LEAKAGE"


@pytest.mark.parametrize("column", ["bpe_code", "BpE_CoDe", " BPE_CODE "])
def test_hidden_assignment_column_alias_is_rejected(tmp_path, column):
    path = write_input(tmp_path / "input", bpe_code="HIDDEN", bpe_column=column)
    with pytest.raises(SnapshotError) as exc:
        load(path)
    assert exc.value.error.details["reason"] == "PUBLIC_TRUTH_LEAKAGE"


def test_retained_resource_test_assumption_is_not_promoted_to_fact(tmp_path):
    snapshot = load(write_input(tmp_path / "input", assumed=True))
    obj = snapshot.package.objects[0]
    assert obj.state == "UNKNOWN"
    assert obj.properties["input_role"] == "TEST_ASSUMPTION"
    assert "RESOURCE_ASSUMPTIONS_UNCONFIRMED" in snapshot.design_missing_items


def test_parent_escape_and_hidden_truth_roles_are_rejected(tmp_path):
    path = write_input(tmp_path / "input")
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["files"][0]["path"] = "../hidden_truth/full_design.gpkg"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(SnapshotError):
        load(path)


def test_unsupported_source_schema_is_rejected(tmp_path):
    path = write_input(tmp_path / "input")
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["schema_version"] = "2.0"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(SnapshotError) as exc:
        load(path)
    assert exc.value.error.code == "VERSION_CONFLICT"


def test_duplicate_source_codes_are_not_silently_collapsed(tmp_path):
    path = write_input(tmp_path / "input")
    frame = gpd.read_file(path.parent / "survey.gpkg", layer="IMB")
    import pandas as pd

    frame = gpd.GeoDataFrame(
        pd.concat([frame, frame], ignore_index=True), crs=frame.crs
    )
    frame.to_file(path.parent / "survey.gpkg", layer="IMB", driver="GPKG")
    manifest = json.loads(path.read_text(encoding="utf-8"))
    for record in manifest["files"]:
        if record["role"] == "PUBLIC_GIS":
            p = path.parent / record["path"]
            record.update(
                sha256=hashlib.sha256(p.read_bytes()).hexdigest().upper(),
                size=p.stat().st_size,
            )
    path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(SnapshotError) as exc:
        load(path)
    assert exc.value.error.details["reason"] == "DUPLICATE_SOURCE_CODE"
