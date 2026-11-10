"""Trusted bounded OSM registration; command JSON cannot choose a server/path."""

from uuid import uuid5

from cad2gis.scene.providers.osm import OSMRequest
from cad2gis.scene.service import SceneError

from .scene_runtime import callback


def acquire(adapter, snapshot, role):
    from pyproj import Transformer
    from shapely.geometry import shape
    from shapely.ops import transform

    if adapter.osm is None:
        raise SceneError(
            "CAPABILITY_UNAVAILABLE",
            reason="OSM_COMMAND_ADAPTER_NOT_REGISTERED",
            local_import_available=True,
        )
    manifest = snapshot.package.manifest
    if manifest.aoi is None:
        raise SceneError(
            "INVALID_REQUEST", reason="OSM_AOI_REQUIRED", local_import_available=True
        )
    try:
        aoi = shape(manifest.aoi.to_record())
        projected = transform(
            Transformer.from_crs(manifest.project_crs, 4326, always_xy=True).transform,
            aoi,
        )
        west, south, east, north = (float(x) for x in projected.bounds)
        request = OSMRequest(
            bounds=(south, west, north, east),
            role=role,
            sample_kind=manifest.sample_kind,
            max_features=min(adapter.max_features, 5000),
        )
    except (ValueError, TypeError, OverflowError) as exc:
        raise SceneError(
            "INVALID_REQUEST",
            reason="OSM_AOI_OUTSIDE_SMALL_QUERY_LIMIT",
            local_import_available=True,
        ) from exc
    result = adapter.osm.acquire(
        request,
        source_ref="registered-osm-" + role,
        source_id=uuid5(manifest.project_uuid, "registered-osm-" + role),
        mode="PREFER_CACHE",
        cancelled=callback(),
    )
    if result.resource is None:
        raise SceneError(
            "IMPORT_FAILED",
            reason="OSM_NO_USABLE_CONTEXT",
            status=result.status,
            missing_items=result.missing_items,
            local_import_available=True,
        )
    return adapter.osm.root, result.resource, {"name": "name"}
