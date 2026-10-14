from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from cad2gis.commands.models import CommandExecution, CommandRequest, CommandResult
from cad2gis.commands.mock import MockProvider
from cad2gis.commands.registry import COMMAND_IDS, descriptors


def request(provider, command="project.check_readiness", channel="QGIS", **params):
    return CommandRequest(request_id=uuid4(), command_id=command, actor_id="reviewer-1",
                          channel=channel, context=provider.context(), parameters=params)


def execution(req, preview, **changes):
    payload = dict(execution_id=uuid4(), request=req, preview_id=preview.preview_id,
                   diff_sha256=preview.diff_sha256, approved_by=req.actor_id,
                   approval_reason="Reviewed evidence and impact")
    payload.update(changes)
    return CommandExecution(**payload)


def test_catalog_freezes_p0_ids_and_only_mock_capabilities():
    assert len(COMMAND_IDS) == len(set(COMMAND_IDS)) == 25
    assert set(COMMAND_IDS) == {
        "scene.define_aoi", "scene.resolve_admin_area", "scene.fetch_roads", "scene.fetch_buildings",
        "scene.import_context_data", "scene.audit_sources", "scene.build_package", "project.check_readiness",
        "selection.inspect", "cad.audit", "mapping.inspect", "conversion.preview", "topology.assemble_preview",
        "gap.list", "gap.generate_candidates", "trace.run", "corridor.expand_display", "design.check_readiness",
        "design.generate_portfolio", "design.compare_candidates", "design.preview_impact", "review.preview_decision",
        "review.apply_decision", "validation.run", "draft.freeze",
    }
    catalog = descriptors()
    assert {d.command_id for d in catalog} == set(COMMAND_IDS)
    assert all(d.implementation == "MOCK_ONLY" for d in catalog)
    assert all(d.agent_exposure == "NONE" for d in catalog if d.risk == "WRITE")
    assert all(d.parameters_schema["additionalProperties"] is False for d in catalog)


def test_qgis_agent_script_get_identical_read_data_and_uuid_refs():
    provider = MockProvider()
    results = [provider.request(request(provider, "selection.inspect", channel))
               for channel in ("QGIS", "AGENT", "SCRIPT")]
    assert results[0].data == results[1].data == results[2].data
    assert results[0].data["items"][0]["fw_uuid"]
    assert all(result.provenance == "MOCK" for result in results)


def test_readonly_responses_are_detached_from_provider():
    provider = MockProvider()
    first = provider.request(request(provider, "selection.inspect"))
    first.data["items"][0]["code"] = "corrupted"
    assert provider.request(request(provider, "selection.inspect")).data["items"][0]["code"] != "corrupted"


@pytest.mark.parametrize("command,params", [
    ("missing.command", {}), ("project.check_readiness", {"shell": "x"}),
    ("gap.list", {"limit": True}), ("gap.list", {"limit": 101}),
    ("trace.run", {"object_uuid": "not-a-uuid"}),
])
def test_unknown_commands_and_invalid_parameters_return_typed_error(command, params):
    provider = MockProvider()
    result = provider.request(request(provider, command, **params))
    assert result.status == "FAILED"
    assert result.error.code in {"COMMAND_NOT_FOUND", "INVALID_REQUEST"}
    assert provider.context().revision == 0


@pytest.mark.parametrize("field,value,code", [
    ("project_uuid", uuid4(), "CONTEXT_MISMATCH"),
    ("scene_uuid", uuid4(), "CONTEXT_MISMATCH"),
    ("revision", 99, "REVISION_CONFLICT"),
    ("project_crs", "EPSG:4326", "CONTEXT_MISMATCH"),
])
def test_context_guards_every_read_and_preview(field, value, code):
    provider = MockProvider()
    req = request(provider)
    req.context = req.context.model_copy(update={field: value})
    assert provider.request(req).error.code == code


def test_ruleset_change_invalidates_context():
    provider = MockProvider()
    req = request(provider)
    req.context.versions.ruleset = "new-rules"
    assert provider.request(req).error.code == "VERSION_CONFLICT"


def test_crs_and_import_failure_fixtures_are_actionable():
    blocked = MockProvider("crs_blocked")
    assert blocked.request(request(blocked)).data["ready"] is False
    assert blocked.preview(request(blocked, "topology.assemble_preview")).error.code == "CRS_REQUIRED"
    failed = MockProvider("import_failure")
    req = request(failed, "scene.import_context_data", role="roads", source_ref="local-input-1")
    assert failed.preview(req).error.code == "IMPORT_FAILED"


def test_topology_gap_and_fibre_breakpoint_stop_without_inference():
    provider = MockProvider("topology_gap")
    gaps = provider.request(request(provider, "gap.list"))
    assert gaps.data["items"][0]["rule_id"] == "topology.unconnected_premise"
    provider = MockProvider("fibre_breakpoint")
    object_id = str(provider.package().objects[0].fw_uuid)
    traced = provider.request(request(provider, "trace.run", object_uuid=object_id, level="FIBRE"))
    assert traced.data["stop_reason"] == "UNKNOWN_SPLICE"
    assert traced.data["status"] == "UNVERIFIABLE"


def test_portfolio_has_three_structurally_distinct_synthetic_candidates():
    provider = MockProvider()
    result = provider.preview(request(provider, "design.generate_portfolio"))
    candidates = result.data["candidates"]
    assert len(candidates) == 3
    assert len({tuple(item["route_segment_uuids"]) for item in candidates}) == 3
    assert result.data["algorithm_status"] == "MOCK_ONLY"
    assert provider.context().revision == 0


def test_corridor_expansion_is_a_temporary_display_and_keeps_source_geometry():
    provider = MockProvider("multi_cable_corridor")
    before = provider.package().model_dump_json()
    corridor = str(provider.package().carriers[0].corridor_uuid)
    result = provider.request(request(provider, "corridor.expand_display", corridor_uuid=corridor))
    assert result.data["temporary"] is True
    assert len(result.data["cable_uuids"]) == 2
    assert provider.package().model_dump_json() == before


def review(provider):
    candidate = next(o for o in provider.package().objects if o.state == "CANDIDATE")
    return request(provider, "review.apply_decision", candidate_uuid=str(candidate.fw_uuid),
                   action="ACCEPT", reason="Reviewed synthetic candidate")


def test_execute_requires_preview_approval_and_is_idempotent():
    provider = MockProvider()
    req = review(provider)
    preview = provider.preview(req).preview
    missing = provider.execute(execution(req, preview, approved_by=None))
    assert missing.error.code == "APPROVAL_REQUIRED"
    assert missing.receipt.revision_after == 0
    run = execution(req, preview)
    result = provider.execute(run)
    assert result.status == "SUCCEEDED"
    assert result.receipt.revision_before == 0 and result.receipt.revision_after == 1
    assert result.receipt.publication_status == "NOT_PUBLISHED"
    assert provider.execute(run).model_dump() == result.model_dump()
    assert provider.result(run.execution_id).model_dump() == result.model_dump()
    assert provider.context().revision == 1


def test_preview_is_bound_to_exact_intent_and_actor():
    provider = MockProvider()
    req = review(provider)
    preview = provider.preview(req).preview
    changed = req.model_copy(deep=True)
    changed.parameters["action"] = "REJECT"
    assert provider.execute(execution(changed, preview)).error.code == "PREVIEW_MISMATCH"
    assert provider.execute(execution(req, preview, approved_by="someone-else")).error.code == "APPROVAL_REQUIRED"
    assert provider.context().revision == 0


def test_preview_response_tampering_does_not_change_stored_diff():
    provider = MockProvider()
    req = review(provider)
    preview = provider.preview(req).preview
    preview.diff[0].after = "PUBLISHED"
    result = provider.execute(execution(req, preview))
    assert result.status == "SUCCEEDED"
    assert provider.package().manifest.publication_status == "NOT_PUBLISHED"


def test_stale_and_expired_previews_cannot_execute():
    now = datetime(2026, 10, 14, tzinfo=timezone.utc)
    provider = MockProvider(clock=lambda: now)
    req = review(provider)
    preview = provider.preview(req).preview
    now += timedelta(minutes=6)
    assert provider.execute(execution(req, preview)).error.code == "PREVIEW_EXPIRED"
    stale = MockProvider("stale_preview")
    old = stale.fixture_preview()
    assert stale.execute(execution(old.request, old.preview)).error.code == "REVISION_CONFLICT"


def test_agent_cannot_preview_or_execute_any_write_even_after_forging_approval():
    provider = MockProvider()
    req = review(provider)
    preview = provider.preview(req).preview
    req.channel = "AGENT"
    assert provider.preview(req).error.code == "AGENT_FORBIDDEN"
    assert provider.execute(execution(req, preview)).error.code == "AGENT_FORBIDDEN"


def test_concurrent_execution_commits_one_revision_and_other_preview_goes_stale():
    provider = MockProvider()
    requests = [review(provider), review(provider)]
    runs = [execution(req, provider.preview(req).preview) for req in requests]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(provider.execute, runs))
    assert sorted(r.status for r in results) == ["FAILED", "SUCCEEDED"]
    assert next(r.error.code for r in results if r.error) == "REVISION_CONFLICT"
    assert provider.context().revision == 1


def test_execution_id_reuse_with_different_payload_is_rejected():
    provider = MockProvider()
    req = review(provider)
    run = execution(req, provider.preview(req).preview)
    provider.execute(run)
    run.approval_reason = "Changed after execution"
    assert provider.execute(run).error.code == "IDEMPOTENCY_CONFLICT"


def test_failure_receipt_and_result_are_json_roundtrippable():
    provider = MockProvider()
    req = review(provider)
    run = execution(req, provider.preview(req).preview, diff_sha256="0" * 64)
    result = provider.execute(run)
    assert result.error.code == "PREVIEW_MISMATCH"
    assert result.receipt.status == "FAILED"
    assert CommandResult.model_validate_json(result.model_dump_json()) == result


def test_pagination_is_bounded_and_complete():
    provider = MockProvider()
    first = provider.request(request(provider, "selection.inspect", offset=0, limit=2))
    second = provider.request(request(provider, "selection.inspect", offset=2, limit=100))
    assert first.page.next_offset == 2
    assert second.page.next_offset is None
    all_ids = [x["fw_uuid"] for x in first.data["items"] + second.data["items"]]
    assert len(all_ids) == len(set(all_ids)) == first.page.total


def test_frozen_project_keeps_reads_but_blocks_write_previews():
    provider = MockProvider()
    candidate = next(o for o in provider.package().objects if o.state == "CANDIDATE")
    req = request(provider, "draft.freeze", candidate_uuids=[str(candidate.fw_uuid)], reason="Freeze mock draft")
    assert provider.execute(execution(req, provider.preview(req).preview)).status == "SUCCEEDED"
    assert provider.request(request(provider)).status == "SUCCEEDED"
    assert provider.preview(review(provider)).error.code == "PROJECT_FROZEN"


def test_transaction_failure_keeps_snapshot_and_returns_failed_receipt():
    provider = MockProvider("transaction_failure")
    before = provider.package().model_dump_json()
    req = review(provider)
    run = execution(req, provider.preview(req).preview)
    result = provider.execute(run)
    assert result.error.code == "TRANSACTION_FAILED"
    assert result.receipt.revision_before == result.receipt.revision_after == 0
    assert provider.package().model_dump_json() == before
    assert provider.result(run.execution_id) == result


def test_bound_agent_provider_rejects_a_spoofed_qgis_channel():
    provider = MockProvider(allowed_channel="AGENT")
    result = provider.request(request(provider, channel="QGIS"))
    assert result.error.code == "AGENT_FORBIDDEN"


def test_receipt_binds_preview_hash_versions_actor_and_time():
    provider = MockProvider()
    req = review(provider)
    preview = provider.preview(req).preview
    result = provider.execute(execution(req, preview))
    assert result.receipt.preview_id == preview.preview_id
    assert result.receipt.diff_sha256 == preview.diff_sha256
    assert result.receipt.versions == req.context.versions
    assert result.receipt.actor_id == req.actor_id
    assert result.receipt.completed_at.utcoffset() is not None


def test_preview_expiry_must_have_timezone():
    provider = MockProvider()
    preview = provider.preview(review(provider)).preview.model_dump(mode="json")
    preview["expires_at"] = "2026-10-14T00:00:00"
    from cad2gis.commands.models import CommandPreview
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        CommandPreview.model_validate(preview)


def test_request_id_binds_preview_intent_and_retry_preserves_preview_id():
    provider = MockProvider()
    req = review(provider)
    first = provider.preview(req)
    assert provider.preview(req) == first
    changed = req.model_copy(deep=True)
    changed.parameters["action"] = "REJECT"
    assert provider.preview(changed).error.code == "IDEMPOTENCY_CONFLICT"


def test_result_rejects_inconsistent_receipt_and_correlation():
    from pydantic import ValidationError
    provider = MockProvider()
    req = review(provider)
    result = provider.execute(execution(req, provider.preview(req).preview))
    for field, value in (("status", "FAILED"), ("request_id", str(uuid4())), ("provenance", "REAL")):
        payload = result.model_dump(mode="json")
        payload["receipt"][field] = value
        with pytest.raises(ValidationError):
            CommandResult.model_validate(payload)


@pytest.mark.parametrize("action,fields", [
    ("MODIFY", {"proposed_changes": {"capacity": 24}}),
    ("NEEDS_INFORMATION", {"missing_information": ["capacity"], "responsible_role": "designer"}),
    ("UNDO", {"decision_id": "legacy-decision-1"}),
])
def test_review_contract_preserves_existing_review_action_shapes(action, fields):
    provider = MockProvider()
    req = review(provider)
    req.parameters.update(action=action, **fields)
    assert provider.preview(req).status == "PREVIEW"


def test_context_binds_engineering_snapshot_fingerprint():
    provider = MockProvider()
    req = request(provider)
    payload = req.to_record()
    payload["context"]["scene_fingerprint"] = "f" * 64
    assert provider.request(payload).error.code == "VERSION_CONFLICT"


def test_scene_preview_exposes_typed_scene_and_admin_data_without_design_candidates():
    provider = MockProvider()
    result = provider.preview(request(provider, "scene.resolve_admin_area"))
    assert result.data["candidates"] == []
    assert result.data["scene_manifest"]["aoi"]["type"] == "Polygon"
    area = result.data["scene_manifest"]["admin_areas"][0]
    assert area["official_code"] is None and area["confidence"] is None
    assert area["confirmed"] is False
    assert {row["stage"] for row in result.data["context"]} == {"RAW", "NORMALIZED"}
    assert provider.context().revision == 0


def test_define_aoi_preview_reflects_request_without_changing_scene():
    provider = MockProvider()
    before = provider.package().model_dump_json()
    aoi = dict(type="Polygon", coordinates=[[[0, 0], [10, 0], [10, 10], [0, 0]]])
    result = provider.preview(request(provider, "scene.define_aoi", aoi=aoi, crs="EPSG:32631"))
    assert result.data["scene_manifest"]["aoi"] == aoi
    assert provider.package().model_dump_json() == before


def test_import_failure_does_not_block_defining_aoi():
    provider = MockProvider("import_failure")
    aoi = dict(type="Polygon", coordinates=[[[0, 0], [10, 0], [10, 10], [0, 0]]])
    assert provider.preview(request(provider, "scene.define_aoi", aoi=aoi, crs="EPSG:32631")).status == "PREVIEW"


def test_scene_package_preview_carries_admin_confirmation_and_mapping_intent():
    provider = MockProvider()
    area = provider.package().manifest.admin_areas[0]
    req = request(provider, "scene.build_package", admin_area_uuid=str(area.fw_uuid),
                  confirm_admin=True, mapping_ref="synthetic-mapping-1")
    result = provider.preview(req)
    assert result.status == "PREVIEW"
    assert result.data["scene_manifest"]["admin_areas"][0]["confirmed"] is True
    assert result.data["parameters"]["mapping_ref"] == "synthetic-mapping-1"
    assert provider.package().manifest.admin_areas[0].confirmed is False


def test_admin_confirmation_requires_a_selected_area():
    provider = MockProvider()
    assert provider.preview(request(provider, "scene.build_package", confirm_admin=True)).error.code == "INVALID_REQUEST"
