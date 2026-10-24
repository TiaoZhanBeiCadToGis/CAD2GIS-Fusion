"""Language-neutral additive ECHO contracts and explicit algorithm isolation."""

import json
from pathlib import Path
import subprocess
import sys

from cad2gis.commands.v1_11 import CommandRequestV1_11


def test_echo_contract_import_does_not_load_domain_algorithms():
    code = "import json,sys; import cad2gis.commands.v1_12; print(json.dumps([x for x in sys.modules if x.startswith(('cad2gis.design','geopandas','scipy','shapely','qgis'))]))"
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    assert json.loads(result.stdout) == []


def test_new_envelope_is_negotiated_and_old_contract_stays_strict():
    from uuid import uuid4

    import pytest

    from cad2gis.commands.v1_12 import CommandRequestV1_12, EchoParameters, descriptors
    from tests.commands.test_real_read_provider import snapshot

    req = CommandRequestV1_12(
        request_id=uuid4(),
        command_id="design.propose_echo",
        actor_id="designer",
        channel="AGENT",
        context=snapshot().context(),
        parameters={"policy_ref": "research"},
    )
    assert CommandRequestV1_12.model_validate(req.to_record()) == req
    with pytest.raises(ValueError):
        CommandRequestV1_11.model_validate(req.to_record())
    with pytest.raises(ValueError):
        EchoParameters(policy_ref="research", count=True)
    with pytest.raises(ValueError):
        EchoParameters(policy_ref="research", time_limit_seconds=True)
    catalog = {x.command_id: x for x in descriptors()}
    assert catalog["design.propose_echo"].agent_exposure == "PREVIEW"
    assert catalog["design.transfer_echo"].agent_exposure == "NONE"


def test_portable_echo_schema_assets_exist_and_match():
    import importlib
    from pathlib import Path

    import pytest

    try:
        assets = importlib.import_module(
            "cad2gis.commands.assets_v1_12"
        ).schema_assets()
    except ModuleNotFoundError:
        pytest.fail("Portable ECHO schema assets missing")
    root = Path(__file__).parents[2]
    for relative, expected in assets.items():
        assert json.loads((root / relative).read_text(encoding="utf-8")) == expected
