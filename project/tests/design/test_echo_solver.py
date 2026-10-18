"""Behavioral checks for the actual coupled ECHO model (synthetic inputs)."""

import importlib

import pytest


def api():
    try:
        return importlib.import_module(
            "cad2gis.design.echo.models"
        ), importlib.import_module("cad2gis.design.echo.solver")
    except ModuleNotFoundError as exc:
        pytest.fail(f"ECHO coupled model not implemented: {exc.name}")


def tiny_record():
    return {
        "problem_id": "SYNTHETIC_SHARED",
        "source_digest": "a" * 64,
        "policy_ref": "test:explicit-service-units",
        "policy_version": "1",
        "cost_unit": "SYNTHETIC_SCORE",
        "service_unit": "SERVICE_UNIT",
        "root": "root",
        "nodes": ["root", "junction", "a", "b"],
        "demands": [
            {"demand_id": "d1", "units": 2, "evidence_refs": ["test:d1"]},
            {"demand_id": "d2", "units": 2, "evidence_refs": ["test:d2"]},
        ],
        "sites": [
            {
                "site_id": site,
                "node_id": site,
                "evidence_refs": [f"test:{site}"],
                "specifications": [
                    {"spec_id": "small", "capacity": 2, "cost": 2.0},
                    {"spec_id": "large", "capacity": 4, "cost": 9.0},
                ],
            }
            for site in ["a", "b"]
        ],
        "links": [
            {
                "demand_id": demand,
                "site_id": site,
                "cost": cost,
                "evidence_refs": ["test:access"],
            }
            for demand, site, cost in [
                ("d1", "a", 0),
                ("d1", "b", 6),
                ("d2", "b", 0),
                ("d2", "a", 6),
            ]
        ],
        "corridors": [
            {
                "corridor_id": key,
                "from_node": a,
                "to_node": b,
                "fixed_cost": cost,
                "evidence_refs": [f"test:{key}"],
                "evidence_status": "RESEARCH_ASSUMPTION",
                "specifications": [{"spec_id": "c4", "capacity": 4, "cost": 1.0}],
            }
            for key, a, b, cost in [
                ("shared", "root", "junction", 10),
                ("branch_a", "junction", "a", 1),
                ("branch_b", "junction", "b", 1),
                ("direct_a", "root", "a", 25),
                ("direct_b", "root", "b", 26),
            ]
        ],
    }


def test_joint_open_assignment_and_shared_fixed_charge():
    models, solver = api()
    problem = models.EchoProblem.model_validate(tiny_record())
    before = problem.to_record()
    result = solver.solve_echo(problem, count=1)
    assert result.status == "COMPLETE"
    chosen = result.solutions[0]
    assert chosen.devices == {"a": "small", "b": "small"}
    assert chosen.assignments == {"d1": "a", "d2": "b"}
    assert chosen.corridors == {"branch_a": "c4", "branch_b": "c4", "shared": "c4"}
    assert chosen.corridor_flows == {"branch_a": 2, "branch_b": 2, "shared": 4}
    assert chosen.total_cost == pytest.approx(19)
    assert chosen.verification.status == "PASS"
    assert chosen.optimality_scope == "FINITE_MODEL"
    assert result.construction_grade is False
    assert problem.to_record() == before


def test_fixed_assignment_and_forbidden_corridor_are_joint_constraints():
    models, solver = api()
    data = tiny_record()
    data["fixed_assignments"] = {"d2": "a"}
    data["fixed_corridors"] = {"shared": None}
    solution = solver.solve_echo(
        models.EchoProblem.model_validate(data), count=1
    ).solutions[0]
    assert solution.devices == {"a": "large"}
    assert solution.assignments == {"d1": "a", "d2": "a"}
    assert "shared" not in solution.corridors
    assert solution.total_cost == pytest.approx(41)


def test_portfolio_changes_service_or_used_structure_and_is_repeatable():
    models, solver = api()
    problem = models.EchoProblem.model_validate(tiny_record())
    first = solver.solve_echo(problem, count=3)
    second = solver.solve_echo(problem, count=3)
    assert len(first.solutions) == 3
    assert len({x.structure_digest for x in first.solutions}) == 3
    assert [x.to_record() for x in first.solutions] == [
        x.to_record() for x in second.solutions
    ]
    assert all(x.verification.status == "PASS" for x in first.solutions)


def test_disconnected_cheap_model_never_returns_a_design():
    models, solver = api()
    data = tiny_record()
    data["corridors"] = [
        x for x in data["corridors"] if x["corridor_id"].startswith("branch")
    ]
    result = solver.solve_echo(models.EchoProblem.model_validate(data), count=3)
    assert result.status == "INFEASIBLE" and not result.solutions
    assert "MODEL_INFEASIBLE" in result.missing_items


@pytest.mark.parametrize("field,value", [("units", True), ("units", 0), ("units", 1.2)])
def test_service_units_are_explicit_positive_integers(field, value):
    models, _ = api()
    data = tiny_record()
    data["demands"][0][field] = value
    with pytest.raises(ValueError):
        models.EchoProblem.model_validate(data)


def test_duplicate_identity_and_unknown_fixed_targets_refuse():
    models, _ = api()
    data = tiny_record()
    data["sites"].append(data["sites"][0])
    with pytest.raises(ValueError):
        models.EchoProblem.model_validate(data)
    data = tiny_record()
    data["fixed_assignments"] = {"unknown": "a"}
    with pytest.raises(ValueError):
        models.EchoProblem.model_validate(data)


def test_cancelled_request_cannot_return_an_incumbent():
    models, solver = api()
    problem = models.EchoProblem.model_validate(tiny_record())
    with pytest.raises(ValueError, match="CANCELLED"):
        solver.solve_echo(problem, cancelled=lambda: True)


def test_specification_changes_alone_do_not_fill_portfolio():
    models, solver = api()
    data = tiny_record()
    data["fixed_assignments"] = {"d1": "a", "d2": "a"}
    data["sites"] = [data["sites"][0]]
    data["links"] = [x for x in data["links"] if x["site_id"] == "a"]
    data["corridors"] = [x for x in data["corridors"] if x["corridor_id"] == "direct_a"]
    data["corridors"][0]["specifications"].append(
        {"spec_id": "bigger", "capacity": 8, "cost": 2.0}
    )
    result = solver.solve_echo(models.EchoProblem.model_validate(data), count=3)
    assert len(result.solutions) == 1 and result.status == "EXHAUSTED"
    assert "PORTFOLIO_STRUCTURAL_SHORTFALL" in result.missing_items


def test_parallel_corridors_have_separate_capacity_and_each_charge_once():
    models, solver = api()
    data = tiny_record()
    data["fixed_assignments"] = {"d1": "a", "d2": "a"}
    data["corridors"] = [
        {
            "corridor_id": key,
            "from_node": "root",
            "to_node": "a",
            "fixed_cost": 3.0,
            "specifications": [{"spec_id": "c2", "capacity": 2, "cost": 1.0}],
            "evidence_refs": ["test:parallel"],
            "evidence_status": "RESEARCH_ASSUMPTION",
        }
        for key in ["parallel_a", "parallel_b"]
    ]
    chosen = solver.solve_echo(
        models.EchoProblem.model_validate(data), count=1
    ).solutions[0]
    assert chosen.devices == {"a": "large"}
    assert chosen.corridor_flows == {"parallel_a": 2, "parallel_b": 2}
    assert chosen.total_cost == pytest.approx(23.0)


def test_total_cost_can_exceed_one_individual_cost_limit():
    models, solver = api()
    data = tiny_record()
    for site in data["sites"]:
        for spec in site["specifications"]:
            spec["cost"] = 900_000_000.0
    data["fixed_devices"] = {"a": "small", "b": "small"}
    chosen = solver.solve_echo(
        models.EchoProblem.model_validate(data), count=1
    ).solutions[0]
    assert chosen.total_cost == pytest.approx(1_800_000_015.0)
