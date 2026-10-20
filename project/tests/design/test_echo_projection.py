"""Public facts produce research graph candidates, never hidden assignments."""

import importlib
from uuid import UUID, uuid5

import pytest

from cad2gis.scene.models import EngineeringObject, EngineeringPackage, fingerprint


def projection_api():
    try:
        return importlib.import_module("cad2gis.design.echo.projection")
    except ModuleNotFoundError:
        pytest.fail("ECHO public projection not implemented")


def package():
    from tests.commands.test_real_read_provider import snapshot

    value = EngineeringPackage(manifest=snapshot().package.manifest)
    value.manifest.project_crs = "EPSG:3857"
    value.manifest.crs_confirmed = True
    value.objects = []
    value.topology = []
    value.evidence = []
    value.issues = []
    for index, point in enumerate([[0, 0], [10, 10], [30, 10], [10, 30], [30, 30]]):
        value.objects.append(
            EngineeringObject(
                fw_uuid=uuid5(UUID(int=2), str(index)),
                object_type="SITE" if index == 0 else "IMB",
                state="FACT",
                properties={} if index == 0 else {"NB_LOC_TOT": 2},
                geometry={"type": "Point", "coordinates": point},
            )
        )
    return value


def policy_record(root):
    return {
        "policy_ref": "test:echo",
        "version": "1",
        "provenance_ref": "test:explicit-research",
        "confirmed": True,
        "root_uuid": str(root),
        "metric_crs": "EPSG:3857",
        "demand_field": "NB_LOC_TOT",
        "service_unit": "HOUSEHOLD_SERVICE_UNIT",
        "device_specs": [{"spec_id": "research8", "capacity": 8, "cost": 5.0}],
        "corridor_specs": [{"spec_id": "research16", "capacity": 16, "cost": 0.1}],
        "fixed_charge_per_m": 1.0,
        "access_cost_per_m": 0.1,
        "max_sites": 4,
        "nearest_sites_per_demand": 3,
    }


def test_public_projection_preserves_inputs_and_generates_real_structures():
    module = projection_api()
    from cad2gis.design.echo.solver import solve_echo

    value = package()
    before = fingerprint(value)
    policy = module.EchoResearchPolicy.model_validate(
        policy_record(value.objects[0].fw_uuid)
    )
    projected = module.project_echo(value, policy)
    result = solve_echo(projected.problem, count=3)
    assert len({x.structure_digest for x in result.solutions}) == 3
    assert sum(x.units for x in projected.problem.demands) == 8
    assert all(
        x.evidence_status == "RESEARCH_ASSUMPTION" for x in projected.problem.corridors
    )
    assert "LEGAL_CORRIDORS_UNVERIFIED" in projected.problem.missing_items
    assert fingerprint(value) == before


def test_hidden_assignment_or_contradictory_demand_cannot_enter_model():
    module = projection_api()
    value = package()
    policy = module.EchoResearchPolicy.model_validate(
        policy_record(value.objects[0].fw_uuid)
    )
    value.objects[1].properties["BPE_CODE"] = "HIDDEN-ANSWER"
    with pytest.raises(ValueError, match="HIDDEN_ASSIGNMENT"):
        module.project_echo(value, policy)
    value.objects[1].properties.pop("BPE_CODE")
    value.objects[1].properties["normalized_fields"] = {"households": 9}
    with pytest.raises(ValueError, match="DEMAND_CONFLICT"):
        module.project_echo(value, policy)


def test_missing_units_and_unconfirmed_policy_refuse_instead_of_guessing():
    module = projection_api()
    value = package()
    record = policy_record(value.objects[0].fw_uuid)
    record["confirmed"] = False
    with pytest.raises(ValueError, match="POLICY_UNCONFIRMED"):
        module.project_echo(value, module.EchoResearchPolicy.model_validate(record))
    record["confirmed"] = True
    value.objects[1].properties["NB_LOC_TOT"] = "NR"
    with pytest.raises(ValueError, match="DEMAND_UNVERIFIABLE"):
        module.project_echo(value, module.EchoResearchPolicy.model_validate(record))


@pytest.mark.parametrize("state", ["UNKNOWN", "CANDIDATE"])
def test_unresolved_public_premise_is_not_silently_dropped(state):
    module = projection_api()
    value = package()
    policy = module.EchoResearchPolicy.model_validate(
        policy_record(value.objects[0].fw_uuid)
    )
    value.objects[1].state = state
    with pytest.raises(ValueError, match="DEMAND_EVIDENCE_REQUIRED"):
        module.project_echo(value, policy)


@pytest.mark.parametrize("selected", ["NB_LOC_TOT", "households"])
def test_conflicting_top_level_demand_aliases_refuse_in_both_directions(selected):
    module = projection_api()
    value = package()
    for row in value.objects[1:]:
        row.properties["households"] = 2
    value.objects[1].properties["households"] = 99
    record = policy_record(value.objects[0].fw_uuid)
    record["demand_field"] = selected
    with pytest.raises(ValueError, match="DEMAND_CONFLICT"):
        module.project_echo(value, module.EchoResearchPolicy.model_validate(record))
