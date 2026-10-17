"""Sealed public EJA02 input from the current canonical working snapshot."""

import json
from dataclasses import dataclass, replace

import geopandas as gpd
from shapely.geometry import shape

from cad2gis.commands.real import ReadSnapshot
from cad2gis.design.staged_generation import detach, record
from cad2gis.design.unified_pipeline import UnifiedDesignRequest
from cad2gis.scene.models import EIGHT_LAYERS, fingerprint
from cad2gis.scene.service import SceneError
from cad2gis.survey_scenarios.models import (
    EvidenceRecord,
    FactStatus,
    ProjectedSurveyScenario,
    TransformationRecord,
)

from .survey import reject_hidden_assignment
from .working_state import state_of


def bindings_for(host):
    selector = getattr(host, '_generation_bindings', None)
    return selector() if selector else host.bindings

_DESIGN_LAYERS = {"BOITE", "CABLE", "ZPM", "ZNRO"}
_METADATA_FIELDS = {
    "raw_fields",
    "normalized_fields",
    "source_cells",
    "source_geometry",
    "source_row_key",
    "FW_UUID",
}
_NORMALIZED = {
    "households": "NB_LOC_TOT",
    "residential_demand": "NB_LOC_RES",
    "commercial_demand": "NB_LOC_PRO",
    "building_type": "TYPE_BATIMENT",
    "floor_count": "NB_ETAGE",
    "floors": "NB_ETAGE",
    "access_mode": "RACCORDEMENT",
}


@dataclass(frozen=True)
class WorkingGenerationInput:
    snapshot: ReadSnapshot
    request: UnifiedDesignRequest
    identity_map: dict
    locks: dict
    identity_mapping_count: int
    content_digest: str

    def basis(self):
        return {
            "snapshot": self.snapshot.to_record(),
            "request": {
                "project_id": self.request.project_id,
                "scenario_id": self.request.scenario.scenario_id,
                "profile_id": self.request.scenario.profile_id,
                "random_seed": self.request.scenario.random_seed,
                "generated_at": self.request.generated_at.isoformat(),
                "config_root": str(self.request.config_root),
                "layers": record(self.request.scenario.public_layers),
                "evidence": record(self.request.scenario.evidence),
                "transformations": record(self.request.scenario.transformations),
                "masked_fields": list(self.request.scenario.masked_fields),
                "source_fingerprints": dict(self.request.scenario.source_fingerprints),
            },
            "identity_map": self.identity_map,
            "locks": self.locks,
            "identity_mapping_count": self.identity_mapping_count,
        }

    def verify(self):
        if fingerprint(self.basis()) != self.content_digest:
            raise SceneError("PREVIEW_MISMATCH", reason="WORKING_INPUT_CHANGED")


def _check_hidden(layer, value):
    if isinstance(value, dict):
        try:
            reject_hidden_assignment(layer, value)
        except (ValueError, TypeError) as exc:
            raise SceneError(
                "INVALID_REQUEST", reason="HIDDEN_ASSIGNMENT_IN_WORKING_INPUT"
            ) from exc
        for child in value.values():
            _check_hidden(layer, child)
    elif isinstance(value, list):
        for child in value:
            _check_hidden(layer, child)


def project_working_input(snapshot, template, *, bindings, native_workspace=None):
    """Preserve UUIDs and observations; only supported public facts enter BASE."""
    if (
        not isinstance(template, UnifiedDesignRequest)
        or template.project_id != "EJA02-MRJ02"
        or template.detail_level.value != "BASE"
    ):
        raise SceneError("CAPABILITY_UNAVAILABLE", reason="STAGED_ADAPTER_UNSUPPORTED")
    snapshot = ReadSnapshot.model_validate(snapshot.to_record())
    if snapshot.package.manifest.project_uuid != bindings.project_uuid:
        raise SceneError("CONTEXT_MISMATCH")
    if (
        not snapshot.package.manifest.crs_confirmed
        or not snapshot.package.manifest.project_crs
    ):
        raise SceneError("CRS_REQUIRED", reason="WORKING_INPUT_CRS_UNCONFIRMED")
    state = state_of(snapshot)
    if state.topology:
        raise SceneError(
            "CAPABILITY_UNAVAILABLE", reason="STAGED_WORKING_RELATION_ADAPTER_REQUIRED"
        )
    records = {
        str(x.fw_uuid): x
        for x in [*snapshot.package.objects, *snapshot.package.topology]
    }
    locks = json.loads(json.dumps(state.locks, allow_nan=False))
    for key, lock in locks.items():
        if (
            not isinstance(lock, dict)
            or key not in records
            or lock.get("object_uuid") != key
            or fingerprint(records[key]) != lock.get("value_digest")
        ):
            raise SceneError("VERSION_CONFLICT", reason="MANUAL_LOCK_VALUE_CHANGED")
    if native_workspace is not None:
        for option in native_workspace.options:
            protected = option.scenario.metadata.get("staged_manual_locks", {})
            if not isinstance(protected, dict):
                raise SceneError("VERSION_CONFLICT", reason="NATIVE_STAGE_LOCK_INVALID")
            native = {
                x.candidate_id: ("candidate", x)
                for x in option.scenario.candidate_objects
            }
            native.update(
                {
                    x.candidate_id: ("candidate-relation", x)
                    for x in option.scenario.candidate_relations
                }
            )
            for candidate_id, lock in protected.items():
                if candidate_id not in native or not isinstance(lock, dict):
                    raise SceneError(
                        "VERSION_CONFLICT", reason="NATIVE_STAGE_LOCK_INVALID"
                    )
                kind, candidate = native[candidate_id]
                key = str(bindings.resolve(kind, candidate_id, scope=option.option_key))
                if key not in records or lock.get("value_digest") != fingerprint(
                    candidate.to_record()
                ):
                    raise SceneError(
                        "VERSION_CONFLICT", reason="NATIVE_STAGE_LOCK_INVALID"
                    )
                inherited = {
                    "object_uuid": key,
                    "actor_id": lock["actor"],
                    "reason": lock["reason"],
                    "value_digest": fingerprint(records[key]),
                    "origin": "NATIVE_STAGE",
                    "native_option": option.option_key,
                    "native_candidate_id": candidate_id,
                    "native_lock": dict(lock),
                }
                if key in locks and locks[key].get("actor_id") != inherited["actor_id"]:
                    raise SceneError(
                        "VERSION_CONFLICT", reason="MANUAL_LOCK_OWNER_CONFLICT"
                    )
                locks.setdefault(key, inherited)
    rows = {name: [] for name in EIGHT_LAYERS}
    identities = {}
    evidence = [x for x in template.scenario.evidence if x.visibility == "PUBLIC"]
    seen = set()
    for obj in snapshot.package.objects:
        key = str(obj.fw_uuid)
        proposal = (
            "legacy_candidate_id" in obj.properties
            or obj.object_type not in EIGHT_LAYERS
        )
        identities[key] = {
            "object_type": obj.object_type,
            "code": obj.code,
            "source_identity": obj.source_identity.to_record()
            if obj.source_identity
            else None,
            "canonical_digest": fingerprint(obj),
            "input": not proposal,
        }
        if proposal:
            identities[key].update(
                native_candidate_id=obj.properties.get("legacy_candidate_id"),
                native_option=obj.properties.get("option_key"),
            )
            continue
        _check_hidden(obj.object_type, obj.properties)
        if obj.object_type in _DESIGN_LAYERS:
            raise SceneError(
                "CAPABILITY_UNAVAILABLE",
                reason="STAGED_WORKING_DESIGN_LAYER_UNSUPPORTED",
            )
        code = obj.code or "FW-" + obj.fw_uuid.hex
        identity = (obj.object_type, code)
        if identity in seen:
            raise SceneError("INVALID_REQUEST", reason="WORKING_CODE_IDENTITY_CONFLICT")
        seen.add(identity)
        properties = {
            k: v for k, v in obj.properties.items() if k not in _METADATA_FIELDS
        }
        normalized = obj.properties.get("normalized_fields", {})
        if not isinstance(normalized, dict):
            raise SceneError(
                "INVALID_REQUEST", reason="WORKING_NORMALIZED_FIELDS_INVALID"
            )
        normalized_targets = {}
        for field, target in _NORMALIZED.items():
            if field in normalized:
                if (
                    target in normalized_targets
                    and normalized_targets[target] != normalized[field]
                ):
                    raise SceneError(
                        "INVALID_REQUEST", reason="NORMALIZED_ALIAS_CONFLICT"
                    )
                normalized_targets[target] = normalized[field]
                properties[target] = normalized[field]
        properties["CODE"] = code
        if obj.geometry is None:
            raise SceneError(
                "INVALID_REQUEST",
                reason="WORKING_INPUT_GEOMETRY_MISSING",
                object_uuid=key,
            )
        properties["geometry"] = (
            shape(obj.geometry.to_record()) if obj.geometry else None
        )
        rows[obj.object_type].append(properties)
        identities[key].update(projected_code=code, code_is_surrogate=obj.code is None)
        for field in properties:
            if field != "geometry" and str(obj.fw_uuid) in {
                str(x.fw_uuid) for x in state.objects
            }:
                evidence.append(
                    EvidenceRecord(
                        obj.object_type,
                        code,
                        field,
                        FactStatus.DERIVED,
                        "WORKING_UUID:" + key,
                        "EXPLICIT_WORKING_INPUT_PROJECTION",
                        "PUBLIC",
                    )
                )
    for relation in snapshot.package.topology:
        identities[str(relation.fw_uuid)] = {
            "object_type": "TOPOLOGY_RELATION",
            "input": False,
            "canonical_digest": fingerprint(relation),
            "native_candidate_id": getattr(relation, "legacy_candidate_id", None),
            "native_option": getattr(relation, "option_key", None),
        }
    for key in locks:
        mapped = identities.get(key, {})
        if not mapped.get("input") and not (
            mapped.get("native_candidate_id") and mapped.get("native_option")
        ):
            raise SceneError(
                "CAPABILITY_UNAVAILABLE",
                reason="STAGED_LOCK_REFERENCE_ADAPTER_REQUIRED",
            )
    layers = {}
    for name in EIGHT_LAYERS:
        frame = template.scenario.public_layers[name]
        columns = list(
            dict.fromkeys([*frame.columns, *(k for row in rows[name] for k in row)])
        )
        if "geometry" not in columns:
            columns.append("geometry")
        layers[name] = gpd.GeoDataFrame(
            rows[name],
            columns=columns,
            geometry="geometry",
            crs=snapshot.package.manifest.project_crs,
        )
    snapshot_digest = fingerprint(snapshot)
    scenario = ProjectedSurveyScenario(
        template.scenario.scenario_id,
        template.scenario.profile_id,
        template.scenario.random_seed,
        layers,
        {},
        tuple(evidence),
        (),
        tuple(sorted(set(template.scenario.masked_fields) | {"IMB.BPE_CODE"})),
        {"WORKING_SNAPSHOT": snapshot_digest},
        snapshot_digest,
        (
            TransformationRecord(
                "ALL",
                "*",
                "PROJECT_WORKING_SNAPSHOT",
                "EXPLICIT_CANONICAL_WORKING_INPUT",
                (("snapshot_digest", snapshot_digest),),
            ),
        ),
    )
    result = WorkingGenerationInput(
        snapshot,
        replace(template, scenario=scenario),
        identities,
        locks,
        sum(
            len(x.get("identity_mappings", []))
            for x in state.imports.values()
            if isinstance(x, dict)
        ),
        "",
    )
    result = replace(
        result,
        request=replace(
            result.request, scenario=replace(scenario, public_layers=detach(layers))
        ),
    )
    return replace(result, content_digest=fingerprint(result.basis()))
