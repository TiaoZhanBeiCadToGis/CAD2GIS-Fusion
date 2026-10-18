import json
from uuid import UUID

import pytest
from pydantic import ValidationError

from cad2gis.scene.models import (
    EngineeringObject, EngineeringPackage, SourceIdentity, VersionSet,
    stable_uuid,
)
from cad2gis.commands.models import CommandRequest


def identity():
    return SourceIdentity(provider="cad", dataset_id="drawing-immutable-id", native_id="A7")


def versions(**overrides):
    return VersionSet(**dict(format="1.0", schema="1.0", ruleset="rules-1",
                             evidence_model="1.0", producer="test-1",
                             source_profile="profile-1", **overrides))


def test_source_uuid_is_stable_across_business_code_and_display_changes():
    source = identity()
    key = stable_uuid(source)
    before = EngineeringObject(fw_uuid=key, object_type="IMB", state="FACT",
                               source_identity=source, code="IMB-1", display_name="Building")
    after = before.model_copy(update={"code": "IMB-99", "display_name": "建筑"})
    assert after.fw_uuid == key == stable_uuid(identity())
    assert UUID(str(key)).version == 5
    assert stable_uuid(source.model_copy(update={"native_id": "A8"})) != key


def test_identity_components_cannot_be_blank():
    with pytest.raises(ValidationError):
        SourceIdentity(provider="cad", dataset_id="", native_id="A7")


def test_unknown_domain_fields_and_values_survive_json_roundtrip():
    record = {"fw_uuid": str(stable_uuid(identity())), "object_type": "FUTURE_LAYER",
              "state": "FUTURE_STATE", "vendor_field": {"enum": "UNKNOWN_VENDOR_VALUE"},
              "properties": {"capacity": None, "mode": "UNRECOGNIZED"}}
    obj = EngineeringObject.model_validate(record)
    assert json.loads(obj.model_dump_json()) == {
        **obj.model_dump(mode="json"), **record,
    }
    assert EngineeringObject.model_validate_json(obj.model_dump_json()).model_dump() == obj.model_dump()


@pytest.mark.parametrize("field", ["format", "schema", "evidence_model"])
def test_unsupported_major_is_rejected(field):
    payload = versions().model_dump()
    payload[field] = "2.0"
    with pytest.raises(ValidationError, match="major"):
        VersionSet.model_validate(payload)


def test_versions_are_independent_and_future_minor_is_preserved():
    payload = versions().model_dump()
    payload.update(schema="1.7", ruleset="expert-rules-2027")
    assert VersionSet.model_validate(payload).schema_version == "1.7"
    assert VersionSet.model_validate(payload).ruleset == "expert-rules-2027"


def test_command_envelopes_reject_extra_fields_coercion_and_empty_actor():
    from copy import deepcopy
    from uuid import uuid4
    from cad2gis.commands import MockProvider
    valid = CommandRequest(request_id=uuid4(), command_id="project.check_readiness",
                           actor_id="reviewer", channel="QGIS", context=MockProvider().context()).to_record()
    invalid = []
    for field, value in (("shell", "anything"), ("actor_id", "")):
        payload = deepcopy(valid)
        payload[field] = value
        invalid.append(payload)
    payload = deepcopy(valid)
    payload["context"]["revision"] = True
    invalid.append(payload)
    for payload in invalid:
        with pytest.raises(ValidationError):
            CommandRequest.model_validate(payload)


def test_non_finite_domain_values_are_rejected():
    with pytest.raises(ValidationError):
        EngineeringObject(fw_uuid=stable_uuid(identity()), object_type="IMB",
                          state="UNKNOWN", properties={"length": float("nan")})


def test_package_type_is_exportable_without_qgis_or_algorithms():
    schema = EngineeringPackage.model_json_schema(by_alias=True)
    assert "SceneManifest" in schema["$defs"]
    assert {"ports", "fibres", "splices", "carriers", "topology", "evidence", "issues"} <= set(schema["properties"])


@pytest.mark.parametrize("coordinates", [[True, 1], ["1", 2], [1], [float("inf"), 2]])
def test_geometry_rejects_invalid_point_coordinates(coordinates):
    from cad2gis.scene.models import Geometry
    with pytest.raises(ValidationError):
        Geometry(type="Point", coordinates=coordinates)
