import json
from uuid import uuid4

import pytest
from cad2gis.commands import CommandRequest, RealCommandProvider
from tests.commands.test_real_read_provider import snapshot
from tests.commands.test_topology_read_adapter import api, ask, load, provider, ref
from tests.commands.topology_fixture import native_case
from tests.design.test_engineering_workspace_review import _workspace
from tests.design.test_engineering_workspace_review import eja02_design as _eja02_design

eja02_design = _eja02_design


def test_contract_version_is_explicitly_negotiated_and_legacy_is_unchanged():
    request_model = api()[2]
    old = RealCommandProvider(snapshot, allowed_channel="SCRIPT", actor_id="designer")
    new = RealCommandProvider(
        snapshot, allowed_channel="SCRIPT", actor_id="designer", contract_version="1.1"
    )
    payload = {
        "request_id": uuid4(),
        "command_id": "selection.inspect",
        "actor_id": "designer",
        "channel": "SCRIPT",
        "context": old.context(),
    }
    assert old.request(CommandRequest(**payload)).status == "SUCCEEDED"
    assert old.request(request_model(**payload)).error.code == "INVALID_REQUEST"
    assert new.request(CommandRequest(**payload)).error.code == "INVALID_REQUEST"
    result = new.request(request_model(**payload))
    assert result.status == "SUCCEEDED" and result.contract_version == "1.1"
    assert all(x.contract_version == "1.0" for x in old.describe())
    assert all(x.contract_version == "1.1" for x in new.describe())
    with pytest.raises(ValueError):
        RealCommandProvider(
            snapshot,
            allowed_channel="SCRIPT",
            actor_id="designer",
            contract_version="2.0",
        )


def test_new_native_results_validate_against_advertised_portable_schemas(tmp_path):
    api()
    from cad2gis.commands.v1_1 import PARAMETER_MODELS, READ_PAYLOADS

    root = tmp_path / "native"
    _, registry = native_case(root)
    value = load(root, registry)
    p = provider(root, registry)
    commands = {
        "object.details": {"object_uuid": str(ref(value, "CABLE", "C-A"))},
        "fibre.inspect": {"cable_uuid": str(ref(value, "CABLE", "C-A"))},
        "fibre.trace": {
            "fibre_uuid": str(ref(value, "FIBRE", "C-A:T01:F01")),
            "direction": "BOTH",
        },
        "capacity.inspect": {"cable_uuid": str(ref(value, "CABLE", "C-A"))},
        "corridor.inspect": {"cable_uuid": str(ref(value, "CABLE", "C-A"))},
        "evidence.inspect": {"evidence_uuid": str(ref(value, "EVIDENCE", "E1"))},
        "topology.issues": {"blocks_design": False},
    }
    descriptors = {x.command_id: x for x in p.describe()}
    for command, parameters in commands.items():
        result = ask(p, command, parameters)
        assert result.status == "SUCCEEDED", result.error
        descriptor = descriptors[command]
        PARAMETER_MODELS[command].model_validate(parameters)
        READ_PAYLOADS[command].model_validate(result.data)
        for schema in (descriptor.parameters_schema, descriptor.result_data_schema):

            def check_refs(value, schema=schema):
                if isinstance(value, dict):
                    if "$ref" in value:
                        assert value["$ref"].startswith("#/$defs/")
                        assert value["$ref"].removeprefix("#/$defs/") in schema["$defs"]
                    for item in value.values():
                        check_refs(item)
                elif isinstance(value, list):
                    for item in value:
                        check_refs(item)

            check_refs(schema)
    invalid = ask(
        p,
        "fibre.trace",
        {"fibre_uuid": str(ref(value, "FIBRE", "C-A:T01:F01")), "direction": "NORTH"},
    )
    assert invalid.error.code == "INVALID_REQUEST"


def test_reviewable_1_1_schema_assets_are_separate_from_legacy():
    api()
    try:
        from cad2gis.commands.assets_v1_1 import schema_assets
    except ImportError:
        pytest.fail("versioned G1 read schema snapshots are not implemented")
    assets = schema_assets()
    from pathlib import Path

    root = Path(__file__).parents[2]
    for name, expected in assets.items():
        assert name.startswith("cad2gis/commands/schemas/v1_1/")
        assert json.loads((root / name).read_text(encoding="utf-8")) == expected


def test_workspace_comparison_preserves_missing_metrics_in_version_1_1(
    tmp_path, eja02_design
):
    from cad2gis.commands.adapters.workspace import read_workspace_snapshot
    from cad2gis.commands.bindings import IdentityBindings
    from tests.commands.topology_fixture import PROJECT

    api()
    root = _workspace(tmp_path, eja02_design)
    bindings = IdentityBindings(PROJECT, "workspace-comparison")
    loader = lambda: read_workspace_snapshot(
        root, bindings, sample_kind="SYNTHETIC_TEST"
    )
    old = RealCommandProvider(loader, allowed_channel="SCRIPT", actor_id="designer")
    assert "design.compare_candidates" not in {x.command_id for x in old.describe()}
    p = RealCommandProvider(
        loader, allowed_channel="SCRIPT", actor_id="designer", contract_version="1.1"
    )
    ids = [
        str(x.fw_uuid)
        for x in loader().package.objects
        if x.object_type == "DESIGN_OPTION"
    ]
    result = ask(p, "design.compare_candidates", {"candidate_uuids": ids[:2]})
    assert result.status == "SUCCEEDED", result.error
    assert len(result.data["candidates"]) == 2
    for row in result.data["candidates"]:
        assert row["metrics"]["new_length_m"] is None
        assert row["metrics"]["reuse_length_m"] is None
        assert row["missing_items"] and row["native_scorecard"]
        assert row["constraint_status"] != "PASS"
