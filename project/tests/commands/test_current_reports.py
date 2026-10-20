"""Report freshness is derived from evaluated business inputs and installed copy."""

import importlib.util
from types import SimpleNamespace
from uuid import uuid4

import pytest

from cad2gis.commands.adapters.working_operations import plan_recompute
from cad2gis.commands.adapters.working_state import WorkingState
from cad2gis.commands.real import ReadSnapshot
from cad2gis.topology.assembly import AssemblyRules
from cad2gis.topology.preview import NetworkPolicy
from tests.topology.test_issues import input_package, rules, uid


@pytest.mark.parametrize(
    "drift", ["none", "copy", "geometry", "policy", "engine", "dirty"]
)
def test_current_report_only_becomes_current_for_exact_evaluated_copy(drift):
    assert importlib.util.find_spec("cad2gis.commands.adapters.current_reports"), (
        "current report binding missing"
    )
    from cad2gis.commands.adapters.current_reports import report_status

    package = input_package()
    policy = NetworkPolicy(
        policy_ref="project",
        assembly_rules=AssemblyRules(
            version="test",
            connection_types=["CABLE_ENDPOINT", "SERVICE_ALLOCATION"],
            root_uuids=[uid(1)],
        ),
        issue_rules=rules(),
    )
    state = WorkingState(
        stage_reviews={
            "installed_generation": {"generation_execution_id": str(uid(999))}
        }
    )
    state = plan_recompute(
        SimpleNamespace(request_id=uuid4(), actor_id="designer"),
        ReadSnapshot(package=package),
        {
            "changed_object_uuids": [str(uid(2))],
            "policy_ref": "project",
            "reason": "Evaluate",
        },
        state,
        policy,
    )
    state.recomputation["engine_digest"] = "a" * 64
    state.recomputation["current_generation_execution_id"] = str(uid(999))
    engine = "a" * 64
    if drift == "copy":
        state.stage_reviews["installed_generation"]["generation_execution_id"] = str(
            uid(998)
        )
    elif drift == "geometry":
        package.objects[1].geometry.coordinates = [2, 0]
    elif drift == "policy":
        policy.assembly_rules.version = "changed"
    elif drift == "engine":
        engine = "b" * 64
    elif drift == "dirty":
        state.dirty_uuids = [str(uid(2))]
    assert report_status(state, package, engine, {"project": policy}) == (
        "CURRENT" if drift == "none" else "REQUIRED"
    )
