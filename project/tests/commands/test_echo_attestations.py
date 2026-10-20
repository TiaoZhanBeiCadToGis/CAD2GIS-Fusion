"""Preview authority belongs to the host registry, not a repinnable bundle."""

import importlib
from uuid import uuid4

import pytest


def api():
    try:
        return importlib.import_module("cad2gis.commands.adapters.echo_attestations")
    except ModuleNotFoundError:
        pytest.fail("Host-owned ECHO preview attestation registry missing")


def test_attestation_is_persistent_and_cannot_be_replaced_by_repinned_bytes(tmp_path):
    module = api()
    artifact, project = uuid4(), uuid4()
    values = {
        "artifact_ref": artifact,
        "project_uuid": project,
        "actor_id": "designer",
        "job_digest": "a" * 64,
        "manifest_digest": "b" * 64,
    }
    module.record_attestation(tmp_path, **values)
    module.verify_attestation(tmp_path, **values)
    module.record_attestation(tmp_path, **values)
    changed = {**values, "job_digest": "c" * 64, "manifest_digest": "d" * 64}
    with pytest.raises(ValueError, match="PREVIEW_MISMATCH"):
        module.record_attestation(tmp_path, **changed)
    with pytest.raises(ValueError, match="PREVIEW_MISMATCH"):
        module.verify_attestation(tmp_path, **changed)
    module.verify_attestation(tmp_path, **values)


def test_missing_attestation_is_not_created_by_read(tmp_path):
    module = api()
    with pytest.raises(ValueError):
        module.verify_attestation(
            tmp_path,
            artifact_ref=uuid4(),
            project_uuid=uuid4(),
            actor_id="designer",
            job_digest="a" * 64,
            manifest_digest="b" * 64,
        )
    assert not list(tmp_path.iterdir())
