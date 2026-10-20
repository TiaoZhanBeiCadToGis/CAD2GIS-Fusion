import shutil
from uuid import UUID, uuid4

import pytest
from cad2gis.commands import RealCommandProvider
from cad2gis.commands.real import SnapshotError
from tests.scene.test_local_scene import PROJECT, SCENE, prepare, service, write_source


def api():
    try:
        from cad2gis.commands.adapters.scene import (
            open_scene_provider,
            read_scene_snapshot,
        )
        from cad2gis.commands.v1_2 import CommandRequestV1_2
    except ImportError:
        pytest.fail("versioned scene/context read integration missing")
    return open_scene_provider, read_scene_snapshot, CommandRequestV1_2


def ask(provider, command, parameters=None, *, channel="SCRIPT", context=None):
    return provider.request(
        api()[2](
            request_id=uuid4(),
            command_id=command,
            actor_id="test-designer",
            channel=channel,
            context=context or provider.context(),
            parameters=parameters or {},
        )
    )


def build(tmp_path):
    root = tmp_path / "source"
    write_source(root)
    svc = service(root)
    return svc.build_scene_package([prepare(svc)], tmp_path / "scene")


def factory(path, channel="SCRIPT", project=PROJECT):
    return api()[0](
        path,
        expected_project_uuid=project,
        expected_scene_uuid=SCENE,
        actor_id="test-designer",
        allowed_channel=channel,
        contract_version="1.2",
    )


def test_three_channels_share_context_uuids_and_summary_without_promoting_objects(
    tmp_path,
):
    scene = build(tmp_path)
    responses = []
    contexts = []
    for channel in ("SCRIPT", "QGIS", "AGENT"):
        provider = factory(scene.path, channel)
        contexts.append(provider.context())
        result = ask(
            provider, "context.inspect", {"stage": "NORMALIZED"}, channel=channel
        )
        assert result.status == "SUCCEEDED", result.error
        assert (
            result.sample_kind == "SYNTHETIC_TEST"
            and result.input_role == "PUBLIC_CONTEXT"
        )
        responses.append(result.data)
        assert ask(provider, "selection.inspect", channel=channel).data["items"] == []
        assert {"scene.inspect", "context.inspect", "context.details"} <= {
            x.command_id for x in provider.describe()
        }
    assert responses[0] == responses[1] == responses[2]
    assert contexts[0] == contexts[1] == contexts[2]
    assert len(responses[0]["items"]) == 1


def test_context_pages_details_evidence_and_raw_link_are_consistent(tmp_path):
    result = build(tmp_path)
    provider = factory(result.path)
    first = ask(provider, "context.inspect", {"limit": 1})
    assert first.page.total == 2 and first.page.next_offset == 1
    second = ask(provider, "context.inspect", {"offset": 1, "limit": 1})
    assert first.data["items"][0]["fw_uuid"] < second.data["items"][0]["fw_uuid"]
    normal = ask(
        provider, "context.inspect", {"role": "roads", "stage": "NORMALIZED"}
    ).data["items"][0]
    details = ask(provider, "context.details", {"feature_uuid": normal["fw_uuid"]})
    assert details.data["feature"] == normal
    assert details.data["raw_feature"]["stage"] == "RAW"
    assert details.data["source"]["source_uuid"] == normal["source_uuid"]
    assert details.data["evidence"][0]["object_uuid"] == normal["fw_uuid"]
    assert (
        ask(
            provider, "context.details", {"feature_uuid": str(UUID(int=999))}
        ).error.code
        == "NOT_FOUND"
    )
    summary = ask(provider, "scene.inspect").data
    assert summary["counts"] == {
        "context_raw": 1,
        "context_normalized": 1,
        "engineering_objects": 0,
        "admin_candidates": 0,
        "issues": 0,
    }
    assert summary["manifest"]["scope"] == "CONTEXT_ONLY"
    assert "ENGINEERING_WORKSPACE_NOT_CREATED" in summary["manifest"]["missing_items"]


def test_scene_provider_rejects_wrong_project_and_changed_files(tmp_path):
    result = build(tmp_path)
    with pytest.raises(SnapshotError) as exc:
        factory(result.path, project=UUID(int=999)).context()
    assert exc.value.error.code == "CONTEXT_MISMATCH"
    provider = factory(result.path)
    context = provider.context()
    with (result.path / "context.gpkg").open("ab") as stream:
        stream.write(b"changed")
    failure = ask(provider, "scene.inspect", context=context)
    assert failure.status == "FAILED" and failure.error.code == "INVALID_REQUEST"
    assert str(result.path) not in failure.model_dump_json()


def test_moving_scene_package_keeps_identity_and_reads_do_not_change_files(tmp_path):
    from tests.scene.test_local_scene import tree_hashes

    result = build(tmp_path)
    before = tree_hashes(result.path)
    context = factory(result.path).context()
    moved = tmp_path / "moved"
    shutil.copytree(result.path, moved)
    assert factory(moved).context() == context
    assert ask(factory(moved), "scene.inspect").status == "SUCCEEDED"
    assert tree_hashes(result.path) == before and tree_hashes(moved) == before


def test_old_contract_does_not_advertise_scene_extension_and_no_write_is_enabled(
    tmp_path,
):
    result = build(tmp_path)
    for version in ("1.0", "1.1"):
        provider = RealCommandProvider(
            lambda: api()[1](
                result.path, expected_project_uuid=PROJECT, expected_scene_uuid=SCENE
            ),
            allowed_channel="SCRIPT",
            actor_id="test-designer",
            contract_version=version,
        )
        assert "context.inspect" not in {x.command_id for x in provider.describe()}
    provider = factory(result.path, "AGENT")
    assert (
        ask(
            provider, "scene.build_package", {"output_ref": "anything"}, channel="AGENT"
        ).error.code
        == "AGENT_FORBIDDEN"
    )
    request = api()[2](
        request_id=uuid4(),
        command_id="scene.inspect",
        actor_id="someone-else",
        channel="AGENT",
        context=provider.context(),
    )
    assert provider.request(request).error.code == "AGENT_FORBIDDEN"
