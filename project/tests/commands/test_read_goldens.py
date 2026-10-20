import json
import subprocess
import sys
from pathlib import Path
from uuid import UUID

from tests.commands.test_topology_read_adapter import api, load, provider, ref
from tests.commands.topology_fixture import native_case

ROOT = Path(__file__).parents[2]


def generate_results(root):
    _, registry = native_case(root)
    value = load(root, registry)
    p = provider(root, registry)
    cable = str(ref(value, "CABLE", "C-A"))
    splice = ref(value, "SPLICE", "S1")
    relation = next(
        x.fw_uuid
        for x in value.package.topology
        if getattr(x, "owner_uuid", None) == str(splice)
    )
    commands = [
        ("object.details", {"object_uuid": cable}),
        ("fibre.inspect", {"cable_uuid": cable}),
        (
            "fibre.trace",
            {
                "fibre_uuid": str(ref(value, "FIBRE", "C-A:T01:F01")),
                "direction": "BOTH",
            },
        ),
        ("corridor.inspect", {"cable_uuid": cable}),
        ("capacity.inspect", {"cable_uuid": str(ref(value, "CABLE", "C-B"))}),
        ("evidence.inspect", {"evidence_uuid": str(ref(value, "EVIDENCE", "E1"))}),
        ("relation.inspect", {"relation_uuid": str(relation)}),
        ("topology.issues", {"blocks_design": False}),
    ]
    results = []
    for index, (command, parameters) in enumerate(commands):
        request = api()[2](
            request_id=UUID(int=100 + index),
            command_id=command,
            actor_id="designer",
            channel="SCRIPT",
            context=p.context(),
            parameters=parameters,
        )
        result = p.request(request)
        assert result.status == "SUCCEEDED", result.error
        results.append({"parameters": parameters, "result": result.to_record()})
    from cad2gis.commands import RealCommandProvider
    from cad2gis.commands.v1_1 import RichCandidateSummary
    from tests.commands.test_real_read_provider import snapshot

    partial = snapshot()
    partial.rich_candidates = [
        RichCandidateSummary.model_validate(
            {
                **row.to_record(),
                "metrics": {"new_length_m": None, "reuse_length_m": None},
                "constraint_status": "UNVERIFIABLE",
                "missing_items": ["LENGTH_METRICS_UNAVAILABLE"],
            }
        )
        for row in partial.candidates[:2]
    ]
    partial.candidates = None
    compare = RealCommandProvider(
        lambda: partial,
        allowed_channel="SCRIPT",
        actor_id="designer",
        contract_version="1.1",
    )
    parameters = {
        "candidate_uuids": [str(x.candidate_uuid) for x in partial.rich_candidates]
    }
    request = api()[2](
        request_id=UUID(int=108),
        command_id="design.compare_candidates",
        actor_id="designer",
        channel="SCRIPT",
        context=compare.context(),
        parameters=parameters,
    )
    results.append(
        {"parameters": parameters, "result": compare.request(request).to_record()}
    )
    parameters = {
        "fibre_uuid": str(ref(value, "FIBRE", "C-A:T01:F01")),
        "direction": "NORTH",
    }
    request = api()[2](
        request_id=UUID(int=109),
        command_id="fibre.trace",
        actor_id="designer",
        channel="SCRIPT",
        context=p.context(),
        parameters=parameters,
    )
    results.append({"parameters": parameters, "result": p.request(request).to_record()})
    return {
        "contract_version": "1.1",
        "sample_kind": "SYNTHETIC_TEST",
        "examples": results,
    }


def test_native_read_results_match_versioned_synthetic_goldens(tmp_path):
    api()
    golden = ROOT / "cad2gis/commands/fixtures/v1_1/read_goldens.json"
    assert golden.is_file(), "version 1.1 synthetic read golden fixture is missing"
    assert generate_results(tmp_path / "native") == json.loads(
        golden.read_text(encoding="utf-8")
    )


def test_standalone_g1_gate_runs_without_gis_or_qgis():
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/check_g1_read_contracts.py")],
        text=True,
        capture_output=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
