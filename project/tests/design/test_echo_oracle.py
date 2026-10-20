"""Independent exhaustive reference and explanatory hard-constraint checks."""

import importlib

import pytest

from tests.design.test_echo_solver import api, tiny_record


def oracle_api():
    try:
        return importlib.import_module("cad2gis.design.echo.oracle")
    except ModuleNotFoundError:
        pytest.fail("Independent ECHO Oracle not implemented")


def test_tiny_independent_optimum_counts_shared_charge_once():
    oracle = oracle_api()
    models, solver = api()
    problem = models.EchoProblem.model_validate(tiny_record())
    exact = oracle.enumerate_echo(problem, max_states=100_000)
    assert exact.status == "OPTIMAL" and exact.best_cost == pytest.approx(19)
    assert exact.states_examined > 1
    assert exact.optimality_scope == "TINY_EXHAUSTIVE_MODEL"
    assert (
        solver.solve_echo(problem, count=1).solutions[0].total_cost == exact.best_cost
    )


def test_capacity_oracle_rejects_cheapest_overloaded_tree_with_conflict_ids():
    oracle = oracle_api()
    models, solver = api()
    problem = models.EchoProblem.model_validate(tiny_record())
    good = solver.solve_echo(problem, count=1).solutions[0]
    data = problem.to_record()
    data["corridors"][0]["specifications"][0]["capacity"] = 3
    smaller = models.EchoProblem.model_validate(data)
    verdict = oracle.verify_echo(smaller, good)
    assert verdict.status == "FAIL"
    conflict = next(x for x in verdict.conflicts if x.code == "CORRIDOR_CAPACITY")
    assert conflict.object_ids == ["shared"]
    assert conflict.required == 4 and conflict.available == 3
    solved = solver.solve_echo(smaller, count=1).solutions[0]
    assert solved.verification.status == "PASS" and solved.total_cost > good.total_cost


def test_oracle_does_not_trust_solver_cost_or_verification_stamp():
    oracle = oracle_api()
    models, solver = api()
    problem = models.EchoProblem.model_validate(tiny_record())
    solution = solver.solve_echo(problem, count=1).solutions[0]
    forged = solution.model_copy(deep=True)
    forged.total_cost = 0
    assert "COST_MISMATCH" in {
        x.code for x in oracle.verify_echo(problem, forged).conflicts
    }
    forged = solution.model_copy(deep=True)
    forged.assignments.pop("d2")
    assert "DEMAND_ASSIGNMENT" in {
        x.code for x in oracle.verify_echo(problem, forged).conflicts
    }
    forged = solution.model_copy(deep=True)
    forged.corridor_flows["shared"] = 2
    assert "FLOW_CONSERVATION" in {
        x.code for x in oracle.verify_echo(problem, forged).conflicts
    }


@pytest.mark.parametrize("capacity", [2, 3, 4, 8])
def test_tiny_milp_compares_against_separate_enumerator(capacity):
    oracle = oracle_api()
    models, solver = api()
    data = tiny_record()
    data["corridors"][0]["specifications"][0]["capacity"] = capacity
    problem = models.EchoProblem.model_validate(data)
    exact = oracle.enumerate_echo(problem, max_states=100_000)
    result = solver.solve_echo(problem, count=1)
    assert exact.status == "OPTIMAL"
    assert result.solutions[0].total_cost == pytest.approx(exact.best_cost)


def test_exhaustive_state_limit_is_explicit_before_search():
    oracle = oracle_api()
    models, _ = api()
    result = oracle.enumerate_echo(
        models.EchoProblem.model_validate(tiny_record()), max_states=2
    )
    assert result.status == "LIMIT_EXCEEDED"
    assert result.best_cost is None and result.states_examined == 0


def test_independent_flow_reports_disconnected_capacity_cut():
    oracle = oracle_api()
    models, _ = api()
    problem = models.EchoProblem.model_validate(tiny_record())
    checked = oracle.check_decisions(
        problem,
        devices={"a": "small", "b": "small"},
        assignments={"d1": "a", "d2": "b"},
        corridors={"branch_a": "c4", "branch_b": "c4"},
    )
    assert checked.status == "FAIL"
    conflict = next(x for x in checked.conflicts if x.code == "ROOT_CAPACITY_CUT")
    assert conflict.required == 4 and conflict.available == 0
    assert {"a", "b"} <= set(conflict.object_ids)


def test_flow_circulation_cannot_fake_a_different_used_layout():
    oracle = oracle_api()
    models, solver = api()
    data = tiny_record()
    for row in data["corridors"]:
        row["specifications"][0]["capacity"] = 8
    data["corridors"].append(
        {
            "corridor_id": "cross",
            "from_node": "a",
            "to_node": "b",
            "fixed_cost": 0.0,
            "specifications": [{"spec_id": "c4", "capacity": 8, "cost": 0.0}],
            "evidence_refs": ["test:cross"],
            "evidence_status": "RESEARCH_ASSUMPTION",
        }
    )
    problem = models.EchoProblem.model_validate(data)
    solution = solver.solve_echo(problem, count=1).solutions[0]
    solution.corridors = {
        key: "c4" for key in ["shared", "branch_a", "branch_b", "cross"]
    }
    solution.corridor_flows = {"shared": 4, "branch_a": 5, "branch_b": -1, "cross": 3}
    solution.total_cost = 19.0
    assert "FLOW_CIRCULATION" in {
        x.code for x in oracle.verify_echo(problem, solution).conflicts
    }


def test_structural_digest_is_recomputed_by_verifier():
    oracle = oracle_api()
    models, solver = api()
    problem = models.EchoProblem.model_validate(tiny_record())
    solution = solver.solve_echo(problem, count=1).solutions[0]
    solution.structure_digest = "f" * 64
    assert "STRUCTURE_MISMATCH" in {
        x.code for x in oracle.verify_echo(problem, solution).conflicts
    }


def test_rejected_seed_feeds_exact_decision_cut_and_resolve():
    models, solver = api()
    original = models.EchoProblem.model_validate(tiny_record())
    cheap = solver.solve_echo(original, count=1).solutions[0]
    data = tiny_record()
    data["corridors"][0]["specifications"][0]["capacity"] = 3
    problem = models.EchoProblem.model_validate(data)
    result = solver.solve_echo(problem, count=1, seeds=[cheap])
    assert result.feedback[0].cut_kind == "EXACT_DECISION_NO_GOOD"
    assert "ROOT_CAPACITY_CUT" in {x.code for x in result.feedback[0].conflicts}
    assert result.solutions[0].verification.status == "PASS"
    assert result.solutions[0].total_cost > cheap.total_cost


def test_unknown_seed_identity_does_not_cut_a_valid_represented_layout():
    models, solver = api()
    problem = models.EchoProblem.model_validate(tiny_record())
    seed = solver.solve_echo(problem, count=1).solutions[0]
    seed.devices["unknown-device"] = "unknown-specification"
    result = solver.solve_echo(problem, count=1, seeds=[seed])
    assert result.feedback[0].cut_kind == "NONE"
    assert result.solutions[0].total_cost == pytest.approx(19.0)
