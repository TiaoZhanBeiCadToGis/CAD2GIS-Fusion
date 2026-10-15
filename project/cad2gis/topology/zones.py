"""Bounded two-dimensional coverage diagnostics, never service assignments."""

from cad2gis.scene.service import SceneError, check_cancelled

from .capacity import ACTIVE_STATES
from .issue_models import ZpmCheck


def zpm_checks(network, rules, issue, *, cancelled=None):
    from pyproj import CRS
    from pyproj.exceptions import CRSError
    from shapely import get_num_coordinates
    from shapely.geometry import shape
    from shapely.strtree import STRtree

    package = network.package
    objects = {x.fw_uuid: x for x in package.objects}
    zones = sorted(
        (
            x
            for x in package.objects
            if x.object_type == "ZPM" and x.state in ACTIVE_STATES
        ),
        key=lambda x: str(x.fw_uuid),
    )
    premises = sorted(
        (
            x
            for x in package.objects
            if x.object_type in rules.premise_types and x.state in ACTIVE_STATES
        ),
        key=lambda x: str(x.fw_uuid),
    )
    if any(
        key not in objects or objects[key].object_type not in {"SITE", "BOITE"}
        for key in rules.root_uuids
    ):
        raise SceneError("INVALID_REQUEST", reason="NETWORK_ROOT_INVALID")
    roots = [objects[key] for key in sorted(rules.root_uuids, key=str)]
    missing = set()
    try:
        crs = CRS(package.manifest.project_crs)
    except (CRSError, ValueError, TypeError):
        crs = None
    if not package.manifest.crs_confirmed or crs is None:
        missing.add("CRS_NOT_CONFIRMED")
    if crs is not None and (
        not (crs.is_projected or crs.is_geographic)
        or len(crs.axis_info) != 2
        or not all(axis.unit_name for axis in crs.axis_info)
        or (
            crs.is_geographic
            and any(axis.unit_name != "degree" for axis in crs.axis_info)
        )
    ):
        missing.add("CRS_UNSUPPORTED_FOR_2D")
    if not rules.confirmed:
        missing.add("RULE_NOT_CONFIRMED")
    if not roots:
        missing.add("ROOT_NOT_ASSIGNED")
    if not zones:
        missing.add("ZONE_INVENTORY_MISSING")
    coordinate_count = 0

    def geometry(obj, types):
        nonlocal coordinate_count
        check_cancelled(cancelled)
        if obj.geometry is None or obj.state not in ACTIVE_STATES:
            return None
        geom = shape(obj.geometry.to_record())
        coordinate_count += int(get_num_coordinates(geom))
        if coordinate_count > 1000000:
            raise SceneError("INVALID_REQUEST", reason="NETWORK_GEOMETRY_LIMIT")
        if geom.is_empty or not geom.is_valid or geom.geom_type not in types:
            return None
        if crs is not None and crs.is_geographic:
            west, south, east, north = geom.bounds
            if (
                west < -180
                or east > 180
                or south < -90
                or north > 90
                or east - west > 180
            ):
                return None
        return geom

    valid_zones, zone_geoms, invalid_zones = [], [], []
    for zone in zones:
        geom = geometry(zone, {"Polygon", "MultiPolygon"})
        if geom is None:
            invalid_zones.append(zone)
        else:
            valid_zones.append(zone)
            zone_geoms.append(geom)
    root_geoms = [(root, geometry(root, {"Point"})) for root in roots]
    tree = STRtree(zone_geoms)
    valid_roots = [(root, geom) for root, geom in root_geoms if geom is not None]
    root_tree = STRtree([geom for _, geom in valid_roots])
    pairs = 0

    def query(geom, index=tree):
        nonlocal pairs
        result = index.query(geom, predicate="intersects")
        pairs += len(result)
        if pairs > rules.max_spatial_pairs:
            raise SceneError("INVALID_REQUEST", reason="NETWORK_SPATIAL_LIMIT")
        return sorted(int(x) for x in result)

    if not missing:
        for index, geom in enumerate(zone_geoms):
            for other in query(geom):
                check_cancelled(cancelled)
                if other > index and geom.intersection(zone_geoms[other]).area > 0:
                    issue(
                        "ZPM_OVERLAP",
                        [valid_zones[index].fw_uuid, valid_zones[other].fw_uuid],
                        blocking=True,
                        detail={"kind": "POLYGON_INTERIOR_OVERLAP"},
                    )
    checks = []
    for premise in premises:
        geom = geometry(premise, {"Point"})
        gaps = set(missing)
        if geom is None:
            gaps.add("PREMISE_GEOMETRY_UNKNOWN")
        if invalid_zones:
            gaps.add("ZONE_GEOMETRY_UNKNOWN")
        covered = (
            [
                valid_zones[index].fw_uuid
                for index in query(geom)
                if zone_geoms[index].covers(geom)
            ]
            if geom is not None and not missing
            else []
        )
        if len(covered) > 1:
            status = "FAIL"
            issue(
                "ZPM_OVERLAP",
                [premise.fw_uuid, *covered],
                blocking=True,
                detail={"kind": "MULTIPLE_ZONE_COVERAGE"},
            )
        elif gaps:
            status = "UNVERIFIABLE"
        elif not covered:
            status = "FAIL"
            issue("ZPM_UNCOVERED", [premise.fw_uuid], blocking=True)
        else:
            status = "PASS"
        checks.append(
            ZpmCheck(
                object_uuid=premise.fw_uuid,
                kind="PREMISE_COVERAGE",
                status=status,
                covering_zone_uuids=sorted(covered, key=str),
                missing_items=sorted(gaps),
            )
        )
    zone_lookup = {
        x.fw_uuid: geom for x, geom in zip(valid_zones, zone_geoms, strict=True)
    }
    for zone in zones:
        check_cancelled(cancelled)
        geom = zone_lookup.get(zone.fw_uuid)
        gaps = set(missing)
        if geom is None:
            gaps.add("ZONE_GEOMETRY_UNKNOWN")
        if any(item is None for _, item in root_geoms):
            gaps.add("ROOT_GEOMETRY_UNKNOWN")
        covered = (
            [
                valid_roots[index][0].fw_uuid
                for index in query(geom, root_tree)
                if geom.covers(valid_roots[index][1])
            ]
            if not missing and geom is not None
            else []
        )
        if covered and not missing:
            status = "PASS"
        elif gaps:
            status = "UNVERIFIABLE"
        else:
            status = "FAIL"
            issue("ZPM_NO_ROOT", [zone.fw_uuid], blocking=True)
        checks.append(
            ZpmCheck(
                object_uuid=zone.fw_uuid,
                kind="ZONE_ROOT",
                status=status,
                root_uuids=covered,
                missing_items=sorted(gaps),
            )
        )
    if not zones or not premises:
        missing.add("ZPM_INPUTS_INCOMPLETE")
    return checks, missing
