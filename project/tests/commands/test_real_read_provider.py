import json
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from cad2gis.commands import CommandRequest, MockProvider
from cad2gis.commands.models import ObjectRef, ValidationSummary


def api():
    try:
        from cad2gis.commands.real import ReadSnapshot, RealCommandProvider
    except ImportError:
        pytest.fail("G1 real read provider is not implemented")
    return ReadSnapshot, RealCommandProvider


def snapshot():
    model, _ = api()
    package = MockProvider().package()
    # This is a synthetic domain snapshot, not an implementation of an algorithm.
    fixture = Path(__file__).parents[2] / "cad2gis/commands/fixtures/normal.json"
    candidates = json.loads(fixture.read_text(encoding="utf-8"))["candidates"]
    return model(
        package=package,
        candidates=candidates,
        project_validation=ValidationSummary(status="PASS"),
        design_validation=ValidationSummary(status="UNVERIFIABLE"),
        design_missing_items=["PRODUCT_RULES_UNCONFIRMED"],
    )


def provider(value=None, channel="SCRIPT"):
    value = value or snapshot()
    return api()[1](lambda: value, allowed_channel=channel, actor_id="designer")


def request(
    p, command, *, parameters=None, context=None, request_id=None, channel="SCRIPT"
):
    return CommandRequest(
        request_id=request_id or uuid4(),
        command_id=command,
        actor_id="designer",
        channel=channel,
        context=context or p.context(),
        parameters=parameters or {},
    )


def test_real_reads_have_real_provenance_and_match_g0_payloads():
    from cad2gis.commands.payloads import READ_PAYLOADS

    p = provider()
    for command in [
        "project.check_readiness",
        "design.check_readiness",
        "selection.inspect",
        "gap.list",
        "scene.audit_sources",
        "validation.run",
    ]:
        result = p.request(request(p, command))
        assert result.status == "SUCCEEDED", result
        assert result.provenance == "REAL"
        READ_PAYLOADS[command].model_validate(result.data)
    assert p.request(request(p, "project.check_readiness")).data["ready"] is True
    design = p.request(request(p, "design.check_readiness"))
    assert design.data["ready"] is False
    assert design.data["missing_items"] == ["PRODUCT_RULES_UNCONFIRMED"]


def test_selection_pagination_is_stable_and_results_are_detached():
    value = snapshot()
    p = provider(value)
    first = p.request(request(p, "selection.inspect", parameters={"limit": 2}))
    second = p.request(
        request(p, "selection.inspect", parameters={"offset": 2, "limit": 2})
    )
    expected = sorted(str(x.fw_uuid) for x in value.package.objects)
    assert [
        x["fw_uuid"] for x in first.data["items"] + second.data["items"]
    ] == expected[:4]
    assert first.page.next_offset == 2
    first.data["items"][0]["code"] = "CORRUPTED"
    assert "CORRUPTED" not in [x.code for x in value.package.objects]
    target = value.package.objects[0]
    context = p.context()
    context.selection = [
        ObjectRef(fw_uuid=target.fw_uuid, object_type=target.object_type)
    ]
    selected = p.request(request(p, "selection.inspect", context=context))
    assert [x["fw_uuid"] for x in selected.data["items"]] == [str(target.fw_uuid)]


def test_candidates_are_compared_by_uuid_and_not_generated_by_provider():
    value = snapshot()
    p = provider(value)
    ids = [x.candidate_uuid for x in value.candidates[:2]]
    result = p.request(
        request(
            p,
            "design.compare_candidates",
            parameters={"candidate_uuids": [str(x) for x in ids]},
        )
    )
    assert result.status == "SUCCEEDED"
    assert {x["candidate_uuid"] for x in result.data["candidates"]} == {
        str(x) for x in ids
    }
    assert result.data["algorithm_status"] == "REAL"
    missing = p.request(
        request(
            p,
            "design.compare_candidates",
            parameters={"candidate_uuids": [str(ids[0]), str(uuid4())]},
        )
    )
    assert missing.error.code == "NOT_FOUND"


@pytest.mark.parametrize(
    "change,expected",
    [
        ("revision", "REVISION_CONFLICT"),
        ("rules", "VERSION_CONFLICT"),
        ("evidence", "VERSION_CONFLICT"),
        ("project", "CONTEXT_MISMATCH"),
    ],
)
def test_changed_snapshot_rejects_stale_context(change, expected):
    value = snapshot()
    p = provider(value)
    old = p.context()
    if change == "revision":
        value.package.revision += 1
    elif change == "rules":
        value.package.manifest.versions.ruleset = "new-rules"
    elif change == "evidence":
        value.package.objects[0].properties["evidence_updated"] = True
    else:
        value.package.manifest.project_uuid = uuid4()
    assert (
        p.request(request(p, "selection.inspect", context=old)).error.code == expected
    )


def test_read_request_ids_bind_exact_intent():
    p = provider()
    req = request(p, "selection.inspect")
    assert p.request(req).status == "SUCCEEDED"
    altered = req.model_copy(deep=True)
    altered.parameters = {"limit": 1}
    assert p.request(altered).error.code == "IDEMPOTENCY_CONFLICT"
    assert p.request(req).status == "SUCCEEDED"


def test_unimplemented_commands_and_agent_spoofing_do_not_simulate_success():
    p = provider(channel="AGENT")
    assert (
        p.request(request(p, "selection.inspect", channel="AGENT")).status
        == "SUCCEEDED"
    )
    assert (
        p.request(request(p, "selection.inspect", channel="QGIS")).error.code
        == "AGENT_FORBIDDEN"
    )
    assert (
        p.request(request(p, "draft.freeze", channel="AGENT")).error.code
        == "AGENT_FORBIDDEN"
    )
    p = provider()
    assert (
        p.request(request(p, "topology.assemble_preview")).error.code
        == "CAPABILITY_UNAVAILABLE"
    )
    assert (
        p.preview(request(p, "topology.assemble_preview")).error.code
        == "CAPABILITY_UNAVAILABLE"
    )
    assert p.request({}).error.code == "INVALID_REQUEST"
    assert p.result(uuid4()) is None


def test_describe_advertises_only_available_real_reads():
    p = provider()
    rows = p.describe()
    assert "selection.inspect" in {x.command_id for x in rows}
    assert all(x.risk == "READ" and x.implementation == "REAL" for x in rows)
    assert "draft.freeze" not in {x.command_id for x in rows}


def test_missing_selection_and_changed_object_type_are_rejected():
    p = provider()
    context = p.context()
    context.selection = [ObjectRef(fw_uuid=UUID(int=999), object_type="IMB")]
    assert (
        p.request(request(p, "selection.inspect", context=context)).error.code
        == "NOT_FOUND"
    )
    target = snapshot().package.objects[0]
    context = p.context()
    context.selection = [ObjectRef(fw_uuid=target.fw_uuid, object_type="WRONG_TYPE")]
    assert (
        p.request(request(p, "selection.inspect", context=context)).error.code
        == "NOT_FOUND"
    )


def test_untrusted_actor_is_rejected_before_any_source_read():
    calls = []

    def loader():
        calls.append(True)
        return snapshot()

    p = api()[1](loader, allowed_channel="SCRIPT", actor_id="designer")
    req = request(p, "selection.inspect")
    calls.clear()
    req.actor_id = "untrusted-actor"
    assert p.request(req).error.code == "AGENT_FORBIDDEN"
    assert calls == []


def test_snapshot_rejects_non_json_binding_metadata():
    model, _ = api()
    value = snapshot().to_record()
    value["source_binding"] = {"opaque": object()}
    with pytest.raises(ValueError):
        model.model_validate(value)


@pytest.mark.parametrize(
    "change", ["candidate_kind", "sample_kind", "blocking_pass", "unknown_issue"]
)
def test_snapshot_rejects_inconsistent_domain_summary(change):
    model, _ = api()
    value = snapshot().to_record()
    if change == "candidate_kind":
        candidate_id = value["candidates"][0]["candidate_uuid"]
        for row in value["package"]["objects"]:
            if row["fw_uuid"] == candidate_id:
                row["state"] = "FACT"
    elif change == "sample_kind":
        value["candidates"][0]["sample_kind"] = "REAL"
    elif change == "blocking_pass":
        value["design_validation"] = {"status": "PASS", "blocking_count": 1}
    else:
        value["design_validation"]["issue_uuids"] = [str(uuid4())]
    with pytest.raises(ValueError):
        model.model_validate(value)
