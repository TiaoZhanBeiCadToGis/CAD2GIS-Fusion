import json
from pathlib import Path
import subprocess
import sys

import pytest
from pydantic import ValidationError

from cad2gis.commands.assets import build_assets, example_parameters, validate_result
from cad2gis.commands.fixture_data import FIXTURE_NAMES
from cad2gis.commands.mock import MockProvider
from cad2gis.commands.registry import descriptors
from cad2gis.scene.models import EngineeringPackage, fingerprint
from .test_provider import request


ROOT = Path(__file__).resolve().parents[2]


def test_frozen_assets_match_current_models_catalog_and_fixture_generator():
    for relative, expected in build_assets().items():
        assert json.loads((ROOT / relative).read_text(encoding="utf-8")) == expected, relative


def test_shared_invalid_examples_are_rejected_by_python_models():
    from cad2gis.commands import models as command_models
    from cad2gis.scene import models as scene_models
    records = json.loads((ROOT / "cad2gis/commands/fixtures/invalid_examples.json").read_text(encoding="utf-8"))
    for case in records["cases"]:
        model = getattr(command_models, case["model"], None) or getattr(scene_models, case["model"])
        with pytest.raises(ValidationError):
            model.model_validate(case["record"])


@pytest.mark.parametrize("fixture", FIXTURE_NAMES)
def test_fixed_fixtures_roundtrip_without_losing_unknowns_or_changing_uuid(fixture):
    package = MockProvider(fixture).package()
    before = fingerprint(package)
    again = EngineeringPackage.model_validate_json(package.model_dump_json(by_alias=True))
    assert fingerprint(again) == before
    assert again.model_extra["vendor_extension"]["unknown_enum"] == "VENDOR_FUTURE"
    assert [o.fw_uuid for o in again.objects] == [o.fw_uuid for o in package.objects]


def test_each_p0_command_has_valid_result_payload_and_json_roundtrip():
    provider = MockProvider()
    for descriptor in descriptors():
        req = request(provider, descriptor.command_id, **example_parameters(descriptor.command_id))
        result = provider.request(req)
        assert result.status != "FAILED", (descriptor.command_id, result.error)
        validate_result(result)
        assert descriptor.result_data_schema["type"] == "object"


def test_domain_references_and_global_uuid_uniqueness_are_enforced():
    payload = MockProvider().package().model_dump(mode="json", by_alias=True)
    payload["objects"].append(payload["objects"][0])
    with pytest.raises(ValidationError, match="duplicate"):
        EngineeringPackage.model_validate(payload)
    payload = MockProvider().package().model_dump(mode="json", by_alias=True)
    payload["ports"][0]["owner_uuid"] = "00000000-0000-0000-0000-000000000000"
    with pytest.raises(ValidationError, match="dangling"):
        EngineeringPackage.model_validate(payload)


@pytest.mark.parametrize("table", ["carriers", "fibres"])
def test_typed_cable_reference_cannot_point_to_known_site(table):
    payload = MockProvider().package().model_dump(mode="json", by_alias=True)
    payload[table][0]["cable_uuid"] = payload["objects"][0]["fw_uuid"]
    with pytest.raises(ValidationError, match="CABLE"):
        EngineeringPackage.model_validate(payload)


def test_admin_area_identity_cannot_collide_with_engineering_object():
    payload = MockProvider().package().to_record()
    payload["manifest"]["admin_areas"][0]["fw_uuid"] = payload["objects"][0]["fw_uuid"]
    with pytest.raises(ValidationError, match="duplicate"):
        EngineeringPackage.model_validate(payload)


def test_evidence_and_issues_can_reference_individual_fibres():
    payload = MockProvider("topology_gap").package().model_dump(mode="json", by_alias=True)
    fibre_uuid = payload["fibres"][0]["fw_uuid"]
    payload["evidence"][0]["object_uuid"] = fibre_uuid
    payload["issues"][0]["object_uuids"] = [fibre_uuid]
    package = EngineeringPackage.model_validate(payload)
    assert package.evidence[0].object_uuid == package.fibres[0].fw_uuid
    assert package.issues[0].object_uuids == [package.fibres[0].fw_uuid]


def test_gate_runs_in_fresh_process_without_qgis_or_domain_imports():
    result = subprocess.run([sys.executable, "scripts/check_g0_contracts.py"], cwd=ROOT,
                            capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "25 commands" in result.stdout
    assert "8 fixtures" in result.stdout
