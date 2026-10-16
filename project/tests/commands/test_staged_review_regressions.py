"""Final-review regressions exercise actual planner and managed publishers."""

import shutil
from dataclasses import replace

import pytest

from cad2gis.scene.service import SceneError
from tests.commands.test_effective_generation_input import api, fixture
from tests.commands.test_staged_project import (
    approve,
    batch_params,
    execute,
    request,
    service,
)
from tests.design.test_engineering_workspace_review import (
    eja02_design as eja02_design,  # noqa: PLC0414
)


def test_normalized_values_reach_actual_demand_stage():
    from cad2gis.design.eja02_planner import (
        Eja02PlannerInput,
        audit_eja02_input,
        normalize_eja02_demands,
    )

    snapshot, template, bindings = fixture()
    target = next(x for x in snapshot.package.objects if x.object_type == "IMB")
    total = int(target.properties["NB_LOC_TOT"])
    target.properties["normalized_fields"] = {
        "residential_demand": 1,
        "commercial_demand": total - 1,
        "floors": 99,
    }
    projected = api()(snapshot, template, bindings=bindings)
    planner = Eja02PlannerInput.from_scenario(
        projected.request.scenario, project_id="EJA02-MRJ02", execution_mode="SCENARIO"
    )
    args = {"rule_digest": "a" * 64, "generated_at": template.generated_at}
    audit = audit_eja02_input(planner, **args)
    result = normalize_eja02_demands(planner, audit.stage_run, **args)
    demand = next(x for x in result.demands if x.premise_id == target.code)
    assert (
        demand.residential_demand,
        demand.commercial_demand,
        demand.total_demand,
        demand.floor_count,
    ) == (1, total - 1, total, 99)


def test_conflicting_normalized_aliases_are_not_silently_selected():
    snapshot, template, bindings = fixture()
    target = next(x for x in snapshot.package.objects if x.object_type == "IMB")
    target.properties["normalized_fields"] = {"floor_count": 4, "floors": 99}
    with pytest.raises(SceneError):
        api()(snapshot, template, bindings=bindings)


def external_host(tmp_path, eja02_design, *, ready=False):
    value = service(tmp_path, eja02_design, ready=ready)
    custom = tmp_path / "external-config"
    shutil.copytree(value.generation_template.config_root, custom)
    value.generation_template = replace(value.generation_template, config_root=custom)
    return value, custom / "design/eja02_candidate_scoring_v1.yaml"


@pytest.mark.parametrize(
    ("window", "clear_cache"),
    [
        ("after_reserve", False),
        ("after_reserve", True),
        ("before_publish", False),
    ],
)
def test_external_config_change_cannot_publish_cached_generation(
    tmp_path, eja02_design, window, clear_cache
):
    value, path = external_host(tmp_path, eja02_design)
    execute(value, "project.migrate_review", {})
    intent, _ = approve(
        value,
        "design.regenerate_working_copy",
        {"output_name": "configured", "reason": "exact external rules"},
    )
    reached = []

    def change(stage):
        if stage == window:
            reached.append(stage)
            path.write_text(
                path.read_text(encoding="utf-8") + "\n# changed after approval\n",
                encoding="utf-8",
            )
            if clear_cache:
                value._generation_cache.clear()

    value.failure_hook = change
    result = value.execute(intent)
    assert reached == [window]
    assert result.status == "FAILED", result.to_record()
    assert not (value.generation_root / "configured").exists()
    value.failure_hook = None
    if value.store.get(intent.execution_id)["state"] == "PENDING":
        recovered = value.recover(intent.execution_id)
        assert recovered.status == "FAILED", recovered.to_record()
    assert value.read_snapshot().package.revision == 1


def test_batch_rechecks_registered_context_before_journal_publication(
    tmp_path, eja02_design
):
    value, path = external_host(tmp_path, eja02_design, ready=True)
    execute(value, "project.migrate_review", {})
    intent, _ = approve(value, "review.apply_batch", batch_params(value))

    def change(stage):
        if stage == "before_journal":
            path.write_text(
                path.read_text(encoding="utf-8") + "\n# changed before publication\n",
                encoding="utf-8",
            )

    value.failure_hook = change
    result = value.execute(intent)
    assert result.status == "FAILED", result.to_record()
    assert value._native().summary()["journal_event_count"] == 0
    value.failure_hook = None
    if value.store.get(intent.execution_id)["state"] == "PENDING":
        value.recover(intent.execution_id)
    assert value.read_snapshot().package.revision == 1


def large_host(tmp_path, eja02_design):
    from cad2gis.design.engineering_workspace import write_engineering_workspace
    from cad2gis.design.models import CandidateObject, Scenario
    from tests.commands.test_working_project import service as working_service
    from tests.design.test_engineering_workspace_review import _review_ready_options
    from tests.design.workspace_source_fixture import create_bound_public_source

    result, options = eja02_design
    expanded = []
    for item in _review_ready_options(options):
        scenario = Scenario.from_record(item.scenario.to_record())
        base = scenario.candidate_objects[0].to_record()
        scenario.candidate_objects = [
            CandidateObject.from_record(
                {
                    **base,
                    "candidate_id": f"SYNTHETIC-BATCH-{i:03d}",
                    "code": f"BOX-{i:03d}",
                    "source_objects": ["SHARED-SYNTHETIC-DEPENDENCY"],
                }
            )
            for i in range(101)
        ]
        expanded.append(replace(item, scenario=scenario))
    result, source = create_bound_public_source(result, tmp_path / "source.gpkg")
    path = write_engineering_workspace(
        result,
        tuple(expanded),
        source,
        tmp_path / "workspace",
        output_crs="EPSG:4326",
        generated_at=result.request.generated_at,
    ).path
    old = working_service(tmp_path, eja02_design, path=path)
    old.export_root = tmp_path / "exports"
    old.export_root.mkdir()
    return service(tmp_path, eja02_design, old=old)


@pytest.mark.parametrize("locked", [False, True])
def test_large_batch_keeps_all_effects_and_checks_affected_locks(
    tmp_path, eja02_design, locked
):
    value = large_host(tmp_path, eja02_design)
    execute(value, "project.migrate_review", {})
    option = value._native().options()[0]
    refs = [
        x
        for x in value.read_snapshot().package.objects
        if x.properties.get("option_key") == option
        and x.properties.get("legacy_candidate_id")
    ]
    assert len(refs) == 101
    if locked:
        execute(
            value,
            "review.set_manual_lock",
            {
                "object_uuids": [str(refs[-1].fw_uuid)],
                "locked": True,
                "reason": "preserve affected manual choice",
            },
        )
    params = {
        "intents": [{"candidate_uuid": str(refs[0].fw_uuid), "action": "REJECT"}],
        "reason": "review complete connected component",
    }
    if locked:
        result = value.preview(request(value, "review.apply_batch", params))
        assert result.status == "FAILED"
        assert result.error.details.get("reason") == "MANUAL_LOCK_CONFLICT"
        assert value._native().summary()["journal_event_count"] == 0
    else:
        intent, preview = approve(value, "review.apply_batch", params)
        changes = preview.preview.diff[0].after["changes"]
        assert len(changes) == 101
        batch = value.store.project()
        assert batch["revision"] == 1
        result = value.execute(intent)
        assert result.status == "SUCCEEDED", result.to_record()
        assert result.receipt.revision_after == 2
        transaction = value._native()._events[0]["transaction"]
        with pytest.raises(SceneError, match="INVALID_REQUEST"):
            value._diff(transaction, option, value.read_snapshot())


def test_batch_receipt_preserves_existing_working_revalidation_requirement(
    tmp_path, eja02_design
):
    from cad2gis.commands.adapters.working_state import state_of
    from tests.commands.test_working_project import converted

    old, _, _, _, params = converted(tmp_path, eja02_design)
    old.export_root = tmp_path / "exports"
    old.export_root.mkdir()
    value = service(tmp_path, eja02_design, old=old)
    execute(value, "conversion.commit_working_copy", params)
    assert state_of(value.read_snapshot()).dirty_uuids
    result, _, _ = execute(value, "review.apply_batch", batch_params(value))
    assert result.data["requires_revalidation"] is True
    assert state_of(value.read_snapshot()).dirty_uuids
