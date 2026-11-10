"""Deterministic synthetic G0 data, exclusively for contract integration."""
from __future__ import annotations

from copy import deepcopy
from uuid import NAMESPACE_URL, uuid5

from cad2gis.scene.models import EngineeringPackage

FIXTURE_NAMES = ("normal", "crs_blocked", "import_failure", "topology_gap",
                 "stale_preview", "fibre_breakpoint", "multi_cable_corridor", "transaction_failure")


def uid(name):
    return str(uuid5(NAMESPACE_URL, "fiberweave/g0/synthetic/" + name))


def fixture_record(name):
    if name not in FIXTURE_NAMES:
        raise ValueError(f"unknown fixture: {name}")
    versions = dict(format="1.0", schema="1.0", ruleset="synthetic-rules-1",
                    evidence_model="1.0", producer="fiberweave-g0-mock-1",
                    source_profile="synthetic-profile-1")
    source = dict(source_uuid=uid("source"), identity=dict(provider="SYNTHETIC_TEST",
                  dataset_id="g0-fixed-input-1", native_id="dataset"), sha256="0" * 64,
                  license="CC0-1.0", captured_at="2026-10-14T00:00:00Z",
                  source_crs="EPSG:32631", project_crs="EPSG:32631", object_count=14,
                  confirmed=True)
    def obj(key, kind, x, y, state="FACT", geometry=None):
        return dict(fw_uuid=uid(key), object_type=kind, state=state, code=key.upper(),
                    display_name=key, source_identity=dict(provider="SYNTHETIC_TEST",
                    dataset_id="g0-fixed-input-1", native_id=key),
                    geometry=geometry or dict(type="Point", coordinates=[x, y]),
                    properties={"capacity": None})
    objects = [obj("site", "SITE", 500000, 3000000), obj("boite", "BOITE", 500100, 3000000),
               obj("premise", "IMB", 500200, 3000000), obj("ptech", "PTECH", 500050, 3000000)]
    for index in range(1, 4):
        objects.append(obj(f"route-{index}", "INFRASTRUCTURE", 0, 0,
                           geometry=dict(type="LineString", coordinates=[
                               [500000, 3000000], [500100, 3000000 + index * 20], [500200, 3000000]])))
    objects.append(obj("corridor", "INFRASTRUCTURE", 0, 0,
                       geometry=deepcopy(objects[4]["geometry"])))
    for index in (1, 2):
        objects.append(obj(f"cable-{index}", "CABLE", 0, 0,
                           geometry=deepcopy(objects[4]["geometry"])))
    for layer in ("ZPM", "ZNRO"):
        objects.append(obj(layer.lower(), layer, 0, 0,
                           geometry=dict(type="Polygon", coordinates=[[
                               [499990, 2999990], [500210, 2999990], [500210, 3000100],
                               [499990, 3000100], [499990, 2999990]]])))
    candidates = []
    for index, objective in enumerate(("MIN_NEW_LENGTH", "MAX_REUSE", "RISK_GROWTH_BALANCE"), 1):
        key = f"candidate-{index}"
        objects.append(obj(key, "CABLE", 0, 0, state="CANDIDATE",
                           geometry=deepcopy(objects[index + 3]["geometry"])))
        candidates.append(dict(candidate_uuid=uid(key), objective=objective,
                               route_segment_uuids=[uid(f"route-{index}")],
                               object_uuids=[uid(key)], evidence_uuids=[uid("evidence")],
                               metrics=dict(new_length_m=100 + index * 20, reuse_length_m=index * 25),
                               constraint_status="UNVERIFIABLE", sample_kind="SYNTHETIC_TEST"))
    context = []
    for role in ("roads", "buildings", "admin"):
        for stage in ("RAW", "NORMALIZED"):
            context.append(dict(fw_uuid=uid(f"context-{role}-{stage}"), source_uuid=uid("source"),
                                native_id=f"{role}-1", role=role, stage=stage,
                                geometry=deepcopy(objects[4 if role == "roads" else 2]["geometry"]),
                                crs="EPSG:32631", properties={"original_value": "unknown"},
                                normalization_rule="identity-1" if stage == "NORMALIZED" else None))
    aoi = deepcopy(next(obj["geometry"] for obj in objects if obj["object_type"] == "ZPM"))
    package = dict(manifest=dict(scene_uuid=uid("scene"), project_uuid=uid("project"),
                   versions=versions, sample_kind="SYNTHETIC_TEST", project_crs="EPSG:32631",
                   crs_confirmed=True, aoi=aoi, sources=[source],
                   admin_areas=[dict(fw_uuid=uid("admin-area"), source_uuid=uid("source"),
                                     original_name="Synthetic demo area", localized_names={"en": "Synthetic demo area"},
                                     official_code=None, level=None, confidence=None, confirmed=False, geometry=aoi)],
                   capabilities={
                       "eight_layers": "READ", "relations": "READ", "unknown_extensions": "PASSTHROUGH_ONLY",
                       "echo_net": "UNSUPPORTED", "production_write": "UNSUPPORTED"},
                   artifacts={"context": "context.gpkg", "workspace": "workspace.gpkg"}),
                   revision=0, objects=objects, context=context,
                   planning=[dict(fw_uuid=uid("planning-route"), kind="ROUTE",
                             source_context_uuids=[uid("context-roads-NORMALIZED")])],
                   topology=[dict(fw_uuid=uid("topology"), from_uuid=uid("site"), to_uuid=uid("boite"),
                                  relation_type="UPSTREAM", state="FACT", evidence_uuids=[uid("evidence")])],
                   carriers=[dict(fw_uuid=uid(f"carrier-{i}"), cable_uuid=uid(f"cable-{i}"),
                                  route_segment_uuid=uid("route-1"), corridor_uuid=uid("corridor")) for i in (1, 2)],
                   ports=[dict(fw_uuid=uid("port"), owner_uuid=uid("boite"), port_index=1)],
                   fibres=[dict(fw_uuid=uid("fibre"), cable_uuid=uid("cable-1"), tube_index=1, fibre_index=1)],
                   splices=[dict(fw_uuid=uid("splice"), at_object_uuid=uid("boite"),
                                 from_fibre_uuid=uid("fibre"), to_fibre_uuid=None, state="UNKNOWN")],
                   evidence=[dict(fw_uuid=uid("evidence"), object_uuid=uid("boite"), source_uuid=uid("source"),
                             source_entity_id="synthetic-boite", field_name="capacity", raw_value=None,
                             normalized_value=None, grade="UNKNOWN", confidence=None,
                             rule_id="evidence.keep_unknown", rule_version="1.0")], issues=[],
                   vendor_extension={"unknown_enum": "VENDOR_FUTURE", "keep": None})
    behavior = dict(import_failed=False, transaction_failed=False, trace_stop="UNKNOWN_SPLICE")
    if name == "crs_blocked":
        package["manifest"].update(project_crs=None, crs_confirmed=False, missing_items=["CRS"])
    if name == "import_failure":
        behavior["import_failed"] = True
    if name == "transaction_failure":
        behavior["transaction_failed"] = True
    if name in ("topology_gap", "fibre_breakpoint"):
        package["issues"] = [dict(fw_uuid=uid("gap"), rule_id="topology.unconnected_premise",
                                 severity="ERROR", object_uuids=[uid("premise")], blocks_publication=True,
                                 message_key="issue.unconnected_premise", suggested_command="gap.generate_candidates")]
    if name == "stale_preview":
        package["revision"] = 1
    # Export all defaults, keep assets byte-stable across operating systems.
    return dict(fixture_id=name, sample_kind="SYNTHETIC_TEST", behavior=behavior,
                package=EngineeringPackage.model_validate(package).model_dump(mode="json", by_alias=True),
                candidates=candidates)
