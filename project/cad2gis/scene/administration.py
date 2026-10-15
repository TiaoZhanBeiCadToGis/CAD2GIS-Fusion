"""Cross-source boundary conflicts, without inferring official jurisdiction."""

from uuid import uuid5

from cad2gis.commands.adapters.survey import geometry_record

from .models import IssueRecord


def cross_source_conflicts(areas, project_uuid):
    from shapely import STRtree
    from shapely.geometry import shape

    ordered = sorted(areas, key=lambda x: str(x.fw_uuid))
    geometries = [shape(x.geometry.to_record()) for x in ordered]
    tree = STRtree(geometries)
    result = []
    for index, left in enumerate(ordered):
        for other in sorted(
            int(x) for x in tree.query(geometries[index], predicate="intersects")
        ):
            if other <= index or left.source_uuid == ordered[other].source_uuid:
                continue
            right = ordered[other]
            overlap = geometries[index].intersection(geometries[other])
            if overlap.area <= 0:
                continue
            result.append(
                IssueRecord(
                    fw_uuid=uuid5(
                        project_uuid,
                        f"ADMIN_BOUNDARY_OVERLAP:{left.fw_uuid}:{right.fw_uuid}",
                    ),
                    rule_id="ADMIN_BOUNDARY_OVERLAP",
                    severity="WARNING",
                    object_uuids=[left.fw_uuid, right.fw_uuid],
                    blocks_publication=False,
                    message_key="scene.admin.boundary_overlap",
                    map_geometry=geometry_record(overlap),
                )
            )
    return result
