from uuid import uuid4

import pytest
from cad2gis.commands.models import ValidationSummary
from cad2gis.commands.real import ReadSnapshot
from cad2gis.scene.models import EngineeringPackage, SceneManifest, VersionSet
from tests.scene.test_conversion_bridge import service


def api():
    from cad2gis.commands.conversion import ConversionCommandProvider
    from cad2gis.commands.v1_3 import CommandRequestV1_3

    return ConversionCommandProvider, CommandRequestV1_3


def provider(tmp_path, small_dxf, channel="SCRIPT"):
    value, source = service(tmp_path, small_dxf)
    snapshot = ReadSnapshot(
        package=EngineeringPackage(
            manifest=SceneManifest(
                project_uuid=value.project_uuid,
                scene_uuid=value.scene_uuid,
                versions=VersionSet(
                    ruleset="test", producer="test", source_profile="test"
                ),
                project_crs="EPSG:3857",
                crs_confirmed=True,
                sample_kind="SYNTHETIC_TEST",
            )
        ),
        project_validation=ValidationSummary(status="UNVERIFIABLE"),
    )
    return (
        api()[0](
            lambda: snapshot,
            service=value,
            actor_id="designer",
            allowed_channel=channel,
        ),
        value,
        source,
    )


def request(provider, **changes):
    values = {
        "request_id": uuid4(),
        "command_id": "conversion.preview",
        "actor_id": "designer",
        "channel": provider._channel,
        "context": provider.context(),
        "parameters": {"source_ref": "cad"},
    }
    values.update(changes)
    return api()[1](**values)


@pytest.mark.parametrize("channel", ["SCRIPT", "QGIS", "AGENT"])
def test_real_preview_channels_and_retry(tmp_path, small_dxf, channel):
    value, domain, _ = provider(tmp_path, small_dxf, channel)
    req = request(value)
    result = value.preview(req)
    assert result.status == "PREVIEW", result.error
    assert result.provenance == "REAL" and result.sample_kind == "SYNTHETIC_TEST"
    assert result.preview.contract_version == "1.3"
    assert result.preview.context == req.context
    assert result.preview.requires_approval is False
    assert result.receipt is None
    assert result.data["publication_status"] == "NOT_PUBLISHED"
    assert result.data["layer_counts"]["CABLE"] > 0
    if channel == "SCRIPT":
        from cad2gis.commands.schema import portable_schema
        from cad2gis.commands.v1_3 import CommandResultV1_3

        schema = portable_schema(CommandResultV1_3.model_json_schema())
        assert any(
            clause.get("if", {}).get("properties", {}).get("status", {}).get("const")
            == "PREVIEW"
            and clause.get("then", {})
            .get("properties", {})
            .get("sample_kind", {})
            .get("type")
            == "string"
            and clause.get("then", {})
            .get("properties", {})
            .get("input_role", {})
            .get("type")
            == "string"
            for clause in schema["allOf"]
        )
        missing_labels = result.to_record()
        missing_labels["sample_kind"] = None
        missing_labels["input_role"] = None
        with pytest.raises(ValueError):
            CommandResultV1_3.model_validate(missing_labels)
    assert value.preview(req).to_record() == result.to_record()
    assert (
        domain.open(result.preview.preview_id).business_digest
        == result.data["business_digest"]
    )
    assert value.result(uuid4()) is None
    assert any(
        x.command_id == "conversion.preview" and x.implementation == "REAL"
        for x in value.describe()
    )


def test_identity_context_and_paths_guarded_before_conversion(tmp_path, small_dxf):
    value, domain, _ = provider(tmp_path, small_dxf)
    bad = value.preview(request(value, actor_id="forged"))
    assert bad.error.code == "AGENT_FORBIDDEN"
    bad = value.preview(
        request(value, parameters={"source_ref": "cad", "path": "D:/secret.dwg"})
    )
    assert bad.error.code == "INVALID_REQUEST"
    stale = request(value)
    stale.context.revision += 1
    assert value.preview(stale).error.code == "REVISION_CONFLICT"
    assert not list((domain.scratch_root / "previews").iterdir())


def test_changed_request_id_and_source_invalidate_preview(tmp_path, small_dxf):
    value, _, source = provider(tmp_path, small_dxf)
    req = request(value)
    result = value.preview(req)
    assert result.status == "PREVIEW"
    changed = req.model_copy(deep=True)
    changed.parameters["timeout_seconds"] = 30
    assert value.preview(changed).error.code == "IDEMPOTENCY_CONFLICT"
    source.write_bytes(source.read_bytes() + b"\n")
    assert value.preview(req).error.code == "VERSION_CONFLICT"


def test_preview_contract_schemas_and_no_write_surface():
    from cad2gis.commands.assets_v1_3 import schema_assets
    from cad2gis.commands.v1_3 import ConversionPreviewData, descriptors

    descriptor = next(x for x in descriptors() if x.command_id == "conversion.preview")
    assert descriptor.parameters_schema["required"] == ["source_ref"]
    assert descriptor.agent_exposure == "PREVIEW"
    assert "ConversionPreviewData.schema.json" in " ".join(schema_assets())
    with pytest.raises(ValueError):
        ConversionPreviewData.model_validate({"publication_status": "PUBLISHED"})


def test_wire_cancel_is_cancelled_and_no_artifact_published(tmp_path, small_dxf):
    value, domain, _ = provider(tmp_path, small_dxf)
    result = value.preview(request(value), cancelled=lambda: True)
    assert result.status == "CANCELLED"
    assert result.error.code == "CANCELLED"
    assert not list((domain.scratch_root / "previews").iterdir())


def test_cached_preview_still_checks_exact_artifact_binding(tmp_path, small_dxf):
    import hashlib
    import json

    value, domain, _ = provider(tmp_path, small_dxf)
    req = request(value)
    result = value.preview(req)
    assert result.status == "PREVIEW"
    root = domain.scratch_root / "previews" / str(result.preview.preview_id)
    log = root / "worker.log"
    log.write_bytes(log.read_bytes() + b"updated private diagnostic")
    manifest = root / "conversion_bundle.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    pin = next(x for x in data["files"] if x["path"] == "worker.log")
    pin["sha256"] = hashlib.sha256(log.read_bytes()).hexdigest()
    pin["size_bytes"] = log.stat().st_size
    manifest.write_text(json.dumps(data), encoding="utf-8")
    assert value.preview(req).error.code == "PREVIEW_MISMATCH"
