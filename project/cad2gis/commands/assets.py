"""Generate and verify the reviewable G0 schema/catalog/fixture snapshots."""
from __future__ import annotations

from datetime import datetime, timezone
from copy import deepcopy
from itertools import count
from uuid import UUID

from cad2gis.scene import models as scene
from . import models
from .fixture_data import FIXTURE_NAMES, fixture_record, uid
from .payloads import ExecutionData, PREVIEW_PAYLOADS, PreviewData, READ_PAYLOADS
from .registry import COMMAND_IDS, descriptors
from .schema import portable_schema


def example_parameters(command_id):
    if command_id == "scene.define_aoi":
        return dict(aoi=dict(type="Polygon", coordinates=[[[0, 0], [1, 0], [1, 1], [0, 0]]]), crs="EPSG:32631")
    if command_id == "scene.import_context_data":
        return dict(role="roads", source_ref="synthetic-local-roads")
    if command_id == "trace.run":
        return dict(object_uuid=uid("site"), level="FIBRE")
    if command_id == "corridor.expand_display":
        return dict(corridor_uuid=uid("corridor"))
    if command_id == "design.compare_candidates":
        return dict(candidate_uuids=[uid("candidate-1"), uid("candidate-2")])
    if command_id == "design.preview_impact":
        return dict(candidate_uuid=uid("candidate-1"))
    if command_id.startswith("review."):
        return dict(candidate_uuid=uid("candidate-1"), action="ACCEPT", reason="Reviewed synthetic evidence")
    if command_id == "draft.freeze":
        return dict(candidate_uuids=[uid("candidate-1")], reason="Freeze synthetic draft")
    return {}


def validate_result(result):
    result = models.CommandResult.model_validate_json(result.model_dump_json())
    if result.status in {"FAILED", "CANCELLED"}:
        return result
    payload = ExecutionData if result.receipt else (
        PREVIEW_PAYLOADS.get(result.command_id, PreviewData) if result.status == "PREVIEW" else READ_PAYLOADS[result.command_id])
    payload.model_validate(result.data)
    return result


def _goldens():
    # Import lazily: schema generation itself does not need the Mock runtime.
    from .mock import MockProvider
    index = count()
    provider = MockProvider(clock=lambda: datetime(2026, 10, 14, tzinfo=timezone.utc),
                            id_factory=lambda: UUID(uid(f"golden-{next(index)}")))
    examples = []
    for command_id in COMMAND_IDS:
        req = models.CommandRequest(request_id=uid("request-" + command_id), command_id=command_id,
                                    actor_id="synthetic-reviewer", channel="QGIS", context=provider.context(),
                                    parameters=example_parameters(command_id))
        result = provider.request(req)
        validate_result(result)
        examples.append(dict(request=req.model_dump(mode="json", by_alias=True),
                             result=result.model_dump(mode="json", by_alias=True)))
    req = models.CommandRequest.model_validate(next(x["request"] for x in examples
                                                   if x["request"]["command_id"] == "review.apply_decision"))
    preview = provider.preview(req).preview
    execution = models.CommandExecution(execution_id=uid("golden-execution"), request=req,
                                        preview_id=preview.preview_id, diff_sha256=preview.diff_sha256,
                                        approved_by=req.actor_id, approval_reason="Reviewed mock impact")
    result = provider.execute(execution)
    validate_result(result)
    return {"contract_version": "1.0", "examples": examples,
            "execution": execution.model_dump(mode="json", by_alias=True),
            "execution_result": result.model_dump(mode="json", by_alias=True)}


def schema_assets():
    exported = (models.CommandDescriptor, models.SelectionContext, models.CommandRequest,
                models.CommandPreview, models.CommandExecution, models.CommandReceipt,
                models.CommandResult, models.CommandError, scene.SceneManifest,
                scene.EngineeringPackage, scene.VersionSet, scene.Geometry, ExecutionData)
    result = {}
    for model in exported:
        schema = portable_schema(model.model_json_schema(by_alias=True))
        schema.update({"$schema": "https://json-schema.org/draft/2020-12/schema",
                       "$id": f"urn:fiberweave:g0:1.0:{model.__name__}"})
        result[f"cad2gis/commands/schemas/{model.__name__}.schema.json"] = schema
    result["cad2gis/commands/schemas/catalog.json"] = {
        "contract_version": "1.0", "commands": [d.model_dump(mode="json") for d in descriptors()]}
    return result


def build_assets(*, include_goldens=True):
    result = schema_assets()
    for name in FIXTURE_NAMES:
        result[f"cad2gis/commands/fixtures/{name}.json"] = fixture_record(name)
    if include_goldens:
        goldens = _goldens()
        result["cad2gis/commands/fixtures/command_goldens.json"] = goldens
        invalid = []
        def case(name, model, record):
            invalid.append(dict(case_id=name, model=model, record=record))
        for field in ("format", "schema", "evidence_model"):
            record = deepcopy(fixture_record("normal")["package"]["manifest"]["versions"])
            record[field] = "2.0"
            case("unsupported_" + field + "_major", "VersionSet", record)
        for coordinates in ([True, 2], ["1", 2], [1]):
            case("invalid_point_" + str(len(invalid)), "Geometry", dict(type="Point", coordinates=coordinates))
        record = deepcopy(goldens["execution_result"])
        record["error"] = dict(code="INTERNAL_ERROR", message_key="error.internal_error", retryable=False, details={})
        case("successful_result_with_error", "CommandResult", record)
        record = deepcopy(goldens["examples"][0]["result"])
        record["preview"] = None
        case("preview_result_without_preview", "CommandResult", record)
        result["cad2gis/commands/fixtures/invalid_examples.json"] = {"cases": invalid}
    return result
