"""A current design remains usable by later protected partial regeneration."""

import pytest

from cad2gis.commands.review import ReviewCommandProvider
from tests.commands.test_current_design import execute, request, service
from tests.design.test_engineering_workspace_review import (
    eja02_design as eja02_design,  # noqa: PLC0414
)


@pytest.mark.parametrize("manual_before_install", [False, True])
def test_installed_candidate_lock_flows_into_next_real_partial_copy(
    tmp_path, eja02_design, manual_before_install
):
    host = service(tmp_path, eja02_design)
    execute(host, "project.migrate_review", {})
    initial, _, _ = execute(
        host,
        "design.regenerate_working_copy",
        {"output_name": "first", "reason": "First copy"},
    )
    if manual_before_install:
        from tests.commands.test_planning_project import pbo_params

        initial, _, _ = execute(
            host,
            "design.apply_pbo_location",
            pbo_params(host, initial.execution_id, output_name="adjusted"),
        )
    execute(
        host,
        "design.install_generation",
        {
            "generation_execution_id": str(initial.execution_id),
            "reason": "Choose first",
        },
    )
    source = host._generation_source(initial.execution_id)
    candidate = source.checkpoint.nodes["pbo"].candidate_objects[0].candidate_id
    row = next(
        x
        for entries in source.binding["candidate_identity_map"].values()
        for key, x in entries.items()
        if key == candidate
    )
    execute(
        host,
        "review.set_manual_lock",
        {
            "object_uuids": [row["candidate_uuid"]],
            "locked": True,
            "reason": "Preserve chosen PBO",
        },
    )
    partial, result, _ = execute(
        host,
        "design.regenerate_affected",
        {
            "base_execution_id": str(initial.execution_id),
            "changed_stages": ["CARRIER_ROUTING"],
            "output_name": "second",
            "reason": "Recompute routes only",
        },
    )
    assert result.data["executed_stages"] == [
        "CARRIER_ROUTING",
        "CABLE_CAPACITY",
        "FINAL_REVIEW",
    ]
    source_after = host._generation_source(partial.execution_id)
    locked = source_after.binding["locks"][row["candidate_uuid"]]
    assert locked["actor_id"] == host.actor_id
    execute(
        host,
        "design.install_generation",
        {
            "generation_execution_id": str(partial.execution_id),
            "reason": "Choose protected second",
        },
    )
    current = ReviewCommandProvider(service=host).request(
        request(host, "design.read_current", {})
    )
    assert current.data["generation_execution_id"] == str(partial.execution_id)
    if manual_before_install:
        _, following, _ = execute(
            host,
            "design.regenerate_affected",
            {
                "base_execution_id": str(partial.execution_id),
                "changed_stages": ["CARRIER_ROUTING"],
                "output_name": "third",
                "reason": "Continue with materialized active locks",
            },
        )
        assert following.data["executed_stages"] == [
            "CARRIER_ROUTING",
            "CABLE_CAPACITY",
            "FINAL_REVIEW",
        ]
