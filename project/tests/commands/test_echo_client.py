"""Consumers compare model structure, preserve source references and research gaps."""

import importlib
import importlib.util
import json
from pathlib import Path
from uuid import uuid4

import pytest

from cad2gis.commands.client import PreparedCommand
from cad2gis.commands.echo_models import structure_digest
from cad2gis.commands.v1_12 import CommandRequestV1_12, CommandResultV1_12
from cad2gis.scene.models import fingerprint


def view_module():
    assert importlib.util.find_spec("cad2gis.commands.echo_client"), "typed ECHO consumer missing"
    return importlib.import_module("cad2gis.commands.echo_client")


def portfolio_prepared(change=None):
    data = json.loads((Path(__file__).parents[2] / "cad2gis/commands/fixtures/v1_12/echo_goldens.json").read_text(encoding="utf-8"))
    result = data["examples"][0]["result"]
    req = CommandRequestV1_12(request_id=result["request_id"], command_id="design.propose_echo",
        actor_id="designer", channel="QGIS", context=result["preview"]["context"],
        parameters={"policy_ref": result["data"]["policy_ref"]})
    result["preview"]["intent_sha256"] = fingerprint(req)
    if change:
        change(result)
    return PreparedCommand("fixture", req.model_dump_json(),
                           CommandResultV1_12.model_validate(result).model_dump_json())


def test_typed_portfolio_keeps_crs_gaps_candidate_state_and_exact_structure_selection():
    view = view_module().EchoPortfolioView.from_prepared(portfolio_prepared())
    summary = view.overview()
    assert summary["publication_status"] == "NOT_PUBLISHED"
    assert summary["construction_grade"] is False
    assert summary["missing_items"] and summary["service_units"] == 804
    # Metric policy distances do not relabel the original map coordinates.
    assert view.project_crs == portfolio_prepared().request.context.project_crs == "EPSG:4326"
    options = view.options()
    assert len(options) == 3
    digest = options[0]["structure_digest"]
    layer = view.layer(digest)
    assert all(x.state == "CANDIDATE" for x in layer.objects)
    assert all(x.state == "CANDIDATE" for x in layer.topology)
    params = view.transfer_parameters(digest, reason="chosen research option")
    assert params["structure_digest"] == digest
    assert params["artifact_ref"] == summary["artifact_ref"]
    assert params["artifact_manifest_sha256"] == summary["artifact_manifest_sha256"]
    layer.objects.clear()
    assert view.layer(digest).objects
    summary["missing_items"].clear()
    assert view.overview()["missing_items"]


def test_real_assignment_changes_are_reported_without_claiming_new_physical_routes():
    view = view_module().EchoPortfolioView.from_prepared(portfolio_prepared())
    left, right = [row["structure_digest"] for row in view.options()[:2]]
    diff = view.differences(left, right)
    assert diff["assignments_changed"]
    assert diff["same_physical_layout"] is True
    assert diff["sites_added"] == diff["sites_removed"] == []
    assert diff["corridors_added"] == diff["corridors_removed"] == []
    assert view.differences(left, left)["same_structure"] is True


def test_uuid_namespace_or_capacity_label_alone_cannot_fill_portfolio():
    module = view_module()

    def clone(result):
        original = result["data"]["portfolio"]["solutions"][0]
        other = json.loads(json.dumps(original))
        other["devices"] = {key: "different-spec-label" for key in original["devices"]}
        other["structure_digest"] = structure_digest(other["devices"], other["assignments"], other["corridors"])
        result["data"]["portfolio"]["solutions"][1] = other
        result["data"]["layers"][1] = result["data"]["layers"][0]

    with pytest.raises(ValueError, match="ECHO_CLIENT_STRUCTURE"):
        module.EchoPortfolioView.from_prepared(portfolio_prepared(clone))


@pytest.mark.parametrize("problem", ["missing_layer", "forged_digest", "unverified", "published_object", "wrong_artifact",
                                    "wrong_manifest", "wrong_preview_id"])
def test_invalid_map_or_solution_binding_is_rejected(problem):
    module = view_module()

    def break_binding(result):
        data = result["data"]
        if problem == "missing_layer":
            data["layers"].pop()
        elif problem == "forged_digest":
            data["portfolio"]["solutions"][0]["structure_digest"] = "0" * 64
        elif problem == "unverified":
            data["portfolio"]["solutions"][0]["verification"]["status"] = "FAIL"
        elif problem == "published_object":
            data["layers"][0]["objects"][0]["state"] = "FACT"
        elif problem == "wrong_manifest":
            data["artifact_manifest_sha256"] = "0" * 64
        elif problem == "wrong_preview_id":
            result["preview"]["preview_id"] = str(uuid4())
        else:
            data["layers"][0]["objects"][0]["properties"]["echo_artifact_ref"] = str(uuid4())

    with pytest.raises(ValueError, match="ECHO_CLIENT_"):
        module.EchoPortfolioView.from_prepared(portfolio_prepared(break_binding))


def test_selection_references_exact_objects_and_rejects_other_options_or_unknown_ids():
    module = view_module()
    view = module.EchoPortfolioView.from_prepared(portfolio_prepared())
    left, right = [row["structure_digest"] for row in view.options()[:2]]
    obj = view.layer(left).objects[0]
    refs = view.selection(left, [obj.fw_uuid])
    assert refs[0].fw_uuid == obj.fw_uuid and refs[0].object_type == obj.object_type
    with pytest.raises(ValueError, match="ECHO_CLIENT_SELECTION"):
        view.selection(right, [obj.fw_uuid])
    with pytest.raises(ValueError, match="ECHO_CLIENT_STRUCTURE"):
        view.layer("0" * 64)
    with pytest.raises(ValueError):
        view.transfer_parameters(left, reason=" ")
