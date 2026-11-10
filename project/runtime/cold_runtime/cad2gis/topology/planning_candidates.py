"""Bounded evidence-led topology proposals; no fact mutation."""

import math
from collections import defaultdict
from uuid import UUID, uuid5

from cad2gis.commands.planning_models import (
    NetworkPlanningCandidate,
    NetworkPlanningData,
    PlanningPolicy,
    SharedCarrier,
)
from cad2gis.scene.models import EngineeringPackage, Geometry, fingerprint
from cad2gis.scene.service import SceneError, check_cancelled

from .assembly import STRUCTURED_GRADES, _canonical_package


def _proof(package, object_uuid, field, expected, *, ids=None):
    claims = [
        x
        for x in package.evidence
        if x.object_uuid == object_uuid
        and x.field_name == field
        and x.confirmed
        and x.grade in STRUCTURED_GRADES
    ]
    if any(fingerprint(x.normalized_value) != fingerprint(expected) for x in claims):
        return []
    return sorted(
        (
            x.fw_uuid
            for x in package.evidence
            if x.object_uuid == object_uuid
            and x.field_name == field
            and fingerprint(x.normalized_value) == fingerprint(expected)
            and x.confirmed
            and x.grade in STRUCTURED_GRADES
            and (ids is None or x.fw_uuid in ids)
        ),
        key=str,
    )


def _metric(package):
    from pyproj import CRS
    from pyproj.exceptions import CRSError

    try:
        crs = CRS.from_user_input(package.manifest.project_crs)
        axes = crs.axis_info
        factors = [x.unit_conversion_factor for x in axes[:2]]
        if (
            not package.manifest.crs_confirmed
            or not crs.is_projected
            or len(factors) != 2
        ):
            return None
        if factors[0] != factors[1] or not math.isfinite(factors[0]) or factors[0] <= 0:
            return None
        return factors[0]
    except (ValueError, TypeError, CRSError):
        return None


def _shape(obj):
    from shapely.geometry import shape

    if obj.geometry is None:
        return None
    result = shape(obj.geometry.to_record())
    return (
        result
        if not result.is_empty
        and result.is_valid
        and all(math.isfinite(x) for x in result.bounds)
        else None
    )


def _shared(package, check):
    groups = defaultdict(lambda: (set(), set()))
    objects = {x.fw_uuid: x for x in package.objects}
    for row in package.carriers:
        check()
        cable = objects.get(row.cable_uuid)
        route = objects.get(row.route_segment_uuid)
        corridor = objects.get(row.corridor_uuid)
        if (
            cable is None
            or cable.object_type != "CABLE"
            or route is None
            or corridor is None
        ):
            continue
        if any(
            obj.state not in {"FACT", "APPROVED_DRAFT"}
            for obj in (cable, route, corridor)
        ):
            continue
        if route.object_type != "INFRASTRUCTURE" or corridor.object_type not in {
            "INFRASTRUCTURE",
            "CORRIDOR",
        }:
            continue
        proofs = _proof(
            package,
            row.fw_uuid,
            "carrier_use",
            {
                "cable_uuid": str(row.cable_uuid),
                "route_segment_uuid": str(row.route_segment_uuid),
                "corridor_uuid": str(row.corridor_uuid),
            },
            ids=set(row.evidence_uuids),
        )
        if proofs:
            cables, evidence = groups[row.corridor_uuid, row.route_segment_uuid]
            cables.add(row.cable_uuid)
            evidence.update(proofs)
    return [
        SharedCarrier(
            corridor_uuid=key[0],
            route_segment_uuid=key[1],
            cable_uuids=sorted(cables, key=str),
            evidence_uuids=sorted(proofs, key=str),
        )
        for key, (cables, proofs) in sorted(
            groups.items(), key=lambda x: tuple(map(str, x[0]))
        )
        if len(cables) > 1
    ]


def _overlap(package, check):
    cables = sorted(
        (x for x in package.objects if x.object_type == "CABLE" and x.geometry),
        key=lambda x: str(x.fw_uuid),
    )
    if len(cables) > 500:
        raise SceneError("INVALID_REQUEST", reason="PLANNING_OVERLAP_INPUT_LIMIT")
    result = []
    for index, first in enumerate(cables):
        a = _shape(first)
        if a is None or a.geom_type != "LineString":
            continue
        for second in cables[index + 1 :]:
            check()
            b = _shape(second)
            if (
                b is not None
                and b.geom_type == "LineString"
                and a.intersection(b).length > 0
            ):
                result.append([first.fw_uuid, second.fw_uuid])
    return result


def _facilities(package, policy, metric, check):
    objects = {x.fw_uuid: x for x in package.objects}
    graph = defaultdict(list)
    facilities = [x for x in package.objects if x.object_type == "INFRASTRUCTURE"]
    if len(facilities) > policy.max_facilities:
        raise SceneError("INVALID_REQUEST", reason="PLANNING_FACILITY_INPUT_LIMIT")
    for row in sorted(facilities, key=lambda x: str(x.fw_uuid)):
        check()
        if (
            row.state not in {"FACT", "APPROVED_DRAFT"}
            or row.properties.get("legal_use") is not True
        ):
            continue
        try:
            first, last = (
                UUID(row.properties["from_uuid"]),
                UUID(row.properties["to_uuid"]),
            )
        except (ValueError, TypeError, KeyError):
            continue
        if first == last or first not in objects or last not in objects:
            continue
        ends = [objects[first], objects[last]]
        if any(
            x.object_type != "PTECH" or x.state not in {"FACT", "APPROVED_DRAFT"}
            for x in ends
        ):
            continue
        points = [_shape(x) for x in ends]
        line = _shape(row)
        if (
            line is None
            or line.geom_type != "LineString"
            or any(x is None or x.geom_type != "Point" for x in points)
        ):
            continue
        coordinates = list(line.coords)
        if len(coordinates[0]) != 2 or len(coordinates[-1]) != 2:
            continue
        if coordinates[0] != next(iter(points[0].coords)) or coordinates[-1] != next(
            iter(points[1].coords)
        ):
            continue
        proof = _proof(
            package,
            row.fw_uuid,
            "facility_endpoints",
            {"from_uuid": str(first), "to_uuid": str(last)},
        )
        proof += _proof(package, row.fw_uuid, "legal_use", True)
        if (
            len(proof) < 2
            or not _proof(package, row.fw_uuid, "legal_use", True)
            or not _proof(
                package,
                row.fw_uuid,
                "facility_endpoints",
                {"from_uuid": str(first), "to_uuid": str(last)},
            )
        ):
            continue
        length = line.length * metric
        if length <= 0 or not math.isfinite(length):
            continue
        graph[first].append((last, row.fw_uuid, length, coordinates, proof))
        graph[last].append(
            (first, row.fw_uuid, length, list(reversed(coordinates)), proof)
        )
    return graph


def propose_network(package, policy, params, *, cancelled=None, network_policy=None):
    package = EngineeringPackage.model_validate(package.to_record())
    policy = PlanningPolicy.model_validate(policy.to_record())
    if not policy.confirmed:
        raise SceneError(
            "INVALID_REQUEST", reason="PROJECT_PLANNING_POLICY_UNCONFIRMED"
        )
    if package.manifest.input_role == "HIDDEN_TRUTH":
        raise SceneError("INVALID_REQUEST", reason="HIDDEN_TRUTH_FORBIDDEN")
    check = lambda: check_cancelled(cancelled)
    check()
    metric = _metric(package)
    input_digest = fingerprint(_canonical_package(package))
    policy_digest = fingerprint(policy)
    result = NetworkPlanningData(
        input_digest=input_digest,
        policy_digest=policy_digest,
        shared_carriers=_shared(package, check),
        overlap_pending=_overlap(package, check),
        candidates=[],
        missing_items=[],
    )
    claims = defaultdict(set)
    for row in package.evidence:
        if (
            row.confirmed
            and row.grade in STRUCTURED_GRADES
            and row.field_name
            in {"carrier_use", "facility_endpoints", "legal_use", "tolerance_m"}
        ):
            claims[row.object_uuid, row.field_name].add(
                fingerprint(row.normalized_value)
            )
    if any(len(values) > 1 for values in claims.values()):
        result.missing_items.append("PLANNING_EVIDENCE_CONFLICT")
    levels = params.get("levels", [])
    if any(x not in {"L1", "L2", "L3"} for x in levels):
        raise SceneError("INVALID_REQUEST", reason="PLANNING_LEVEL_INVALID")
    if "L3" in levels:
        from .planning_evidence import evaluate_l3

        evaluate_l3(result, package, policy, network_policy, cancelled=cancelled)
    if not set(levels) & {"L1", "L2"}:
        return result
    objects = {x.fw_uuid: x for x in package.objects}
    try:
        first, last = UUID(str(params["from_uuid"])), UUID(str(params["to_uuid"]))
        source, target = objects[first], objects[last]
    except (ValueError, TypeError, KeyError) as exc:
        raise SceneError("NOT_FOUND", reason="PLANNING_ENDPOINT_REQUIRED") from exc
    if metric is None:
        result.missing_items.append("PROJECT_METRIC_CRS_REQUIRED")
        return result
    shapes = [_shape(x) for x in (source, target)]
    if any(x is None or x.geom_type != "Point" or x.has_z for x in shapes):
        result.missing_items.append("PLANNING_POINT_ENDPOINT_REQUIRED")
        return result

    def candidate(level, segments, coords, length, proof, before=None):
        identity = fingerprint(
            {
                "input": input_digest,
                "policy": policy_digest,
                "level": level,
                "from": str(first),
                "to": str(last),
                "segments": list(map(str, segments)),
            }
        )
        result.candidates.append(
            NetworkPlanningCandidate(
                candidate_uuid=uuid5(package.manifest.project_uuid, identity),
                level=level,
                from_uuid=first,
                to_uuid=last,
                route_segment_uuids=segments,
                geometry=Geometry(
                    type="Point" if level == "L1" else "LineString", coordinates=coords
                ),
                before_geometry=before,
                length_m=length,
                evidence_uuids=sorted(set(proof), key=str),
                rule_version=policy.version,
            )
        )

    if "L1" in levels:
        tolerance = next(
            (
                x
                for x in package.evidence
                if x.fw_uuid == policy.tolerance_evidence_uuid
                and x.field_name == "tolerance_m"
                and type(x.normalized_value) in {int, float}
                and math.isfinite(x.normalized_value)
                and x.normalized_value > 0
                and x.normalized_value == policy.tolerance_m
                and not any(
                    y.object_uuid == x.object_uuid
                    and y.field_name == x.field_name
                    and y.confirmed
                    and y.grade in STRUCTURED_GRADES
                    and (
                        type(y.normalized_value) not in {int, float}
                        or y.normalized_value != policy.tolerance_m
                    )
                    for y in package.evidence
                )
                and x.confirmed
                and x.grade in STRUCTURED_GRADES
            ),
            None,
        )
        distance = shapes[0].distance(shapes[1]) * metric
        if policy.tolerance_m is None or tolerance is None:
            result.missing_items.append("PROJECT_TOLERANCE_EVIDENCE_REQUIRED")
        elif not 0 < distance <= policy.tolerance_m:
            result.missing_items.append("L1_DISTANCE_OUTSIDE_PROJECT_TOLERANCE")
        else:
            candidate(
                "L1",
                [],
                target.geometry.coordinates,
                distance,
                [tolerance.fw_uuid],
                source.geometry,
            )
    if "L2" in levels:
        graph = _facilities(package, policy, metric, check)
        from .planning_paths import bounded_paths

        paths, result.search_truncated = bounded_paths(
            graph, first, last, policy, check
        )
        for cost, segments, nodes in paths:
            coords, proof = [], []
            for node, segment in zip(nodes, segments):
                edge = next(row for row in graph[node] if str(row[1]) == segment)
                line, evidence = edge[3], edge[4]
                coords.extend(line if not coords else line[1:])
                proof.extend(evidence)
            candidate(
                "L2",
                [UUID(x) for x in segments],
                [list(x) for x in coords],
                cost,
                proof,
            )
        found = len(paths)
        if result.search_truncated:
            result.missing_items.append("PLANNING_SEARCH_LIMIT_REACHED")
        if not found:
            result.missing_items.append("NO_EVIDENCED_LEGAL_FACILITY_PATH")
    result.missing_items = sorted(set(result.missing_items))
    return result
