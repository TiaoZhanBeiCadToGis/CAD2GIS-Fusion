from uuid import uuid4

import pytest
from tests.topology.test_changeset import change
from tests.topology.test_impact_preview import service


def provider(tmp_path, channel="SCRIPT"):
    from cad2gis.commands.impact import ImpactCommandProvider
    from cad2gis.topology.preview import NetworkPreviewService

    impact, before, _ = service(tmp_path)
    network = NetworkPreviewService(
        project_uuid=impact.project_uuid,
        scene_uuid=impact.scene_uuid,
        actor_id=impact.actor_id,
        sample_kind=impact.sample_kind,
        scratch_root=tmp_path / "network",
        policies=list(impact.policies.values()),
    )
    return (
        ImpactCommandProvider(
            lambda: before,
            service=network,
            impact_service=impact,
            allowed_channel=channel,
            actor_id="designer",
        ),
        impact,
        before,
    )


def request(provider, **changes):
    from cad2gis.commands.v1_5 import CommandRequestV1_5

    context = provider.context()
    fields = {
        "request_id": uuid4(),
        "command_id": "design.preview_impact",
        "actor_id": "designer",
        "channel": provider._channel,
        "context": context,
        "parameters": {
            "policy_ref": "reviewed-network",
            "changeset": {
                "version": "1.0",
                "base_fingerprint": context.scene_fingerprint,
                "changes": [change()],
            },
        },
    }
    fields.update(changes)
    return CommandRequestV1_5(**fields)


@pytest.mark.parametrize("channel", ["SCRIPT", "QGIS", "AGENT"])
def test_impact_command_uses_real_worker_and_preserves_inherited_reads(
    tmp_path, channel
):
    provider, domain, before = globals()["provider"](tmp_path, channel)
    original = before.to_record()
    req = request(provider)
    result = provider.preview(req)
    assert result.status == "PREVIEW", result.error
    assert result.preview.contract_version == "1.5" and result.receipt is None
    assert result.data["capacity_changes"][0]["after_status"] == "UNVERIFIABLE"
    assert result.preview.requires_approval is False
    assert provider.preview(req).to_record() == result.to_record()
    assert (
        domain.open(
            result.preview.preview_id, provider._load()
        ).report.impact_fingerprint
        == result.data["report_fingerprint"]
    )
    assert (
        provider.request(
            request(provider, command_id="project.check_readiness", parameters={})
        ).status
        == "SUCCEEDED"
    )
    assert before.to_record() == original


def test_impact_cache_rechecks_context_and_cancellation(tmp_path, monkeypatch):
    value, domain, before = provider(tmp_path)
    req = request(value)
    assert value.preview(req).status == "PREVIEW"
    assert value.preview(req, cancelled=lambda: True).status == "CANCELLED"
    original = domain.open

    def changed(*args, **kwargs):
        result = original(*args, **kwargs)
        before.package.revision += 1
        return result

    monkeypatch.setattr(domain, "open", changed)
    assert value.preview(req).error.code == "REVISION_CONFLICT"


def test_client_cannot_send_after_snapshot_or_claim_write_approval(tmp_path):
    value, _, _ = provider(tmp_path)
    req = request(value)
    req.parameters["after_snapshot"] = {}
    assert value.preview(req).error.code == "INVALID_REQUEST"
    assert value.execute({}).status == "FAILED"
