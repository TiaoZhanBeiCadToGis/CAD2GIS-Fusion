"""Small opt-in OSM acquisition with immutable snapshots and explicit fallback."""

import hashlib
import os
import tempfile
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

from pydantic import Field, StrictFloat, StrictInt, model_validator

from cad2gis.commands.adapters.survey import _sha, json_value
from cad2gis.commands.models import WireModel
from cad2gis.scene.models import fingerprint

from ..package import _json, _read_json
from ..service import ContextResource, SceneError, check_cancelled
from .osm_data import interpret, timestamp
from .osm_http import OverpassHTTPTransport

LICENSE = "ODbL-1.0"
ATTRIBUTION = "© OpenStreetMap contributors"
LICENSE_URL = "https://www.openstreetmap.org/copyright"
_POINTER_LOCK = threading.RLock()


class OSMRequest(WireModel):
    bounds: tuple[StrictFloat, StrictFloat, StrictFloat, StrictFloat]
    role: Literal["roads", "buildings"]
    sample_kind: Literal["REAL", "SYNTHETIC_TEST"]
    timeout_seconds: StrictInt = Field(default=20, ge=1, le=30)
    max_response_bytes: StrictInt = Field(
        default=8 * 1024 * 1024, ge=1024, le=32 * 1024 * 1024
    )
    max_features: StrictInt = Field(default=5000, ge=1, le=20000)

    @model_validator(mode="after")
    def small_bounds(self):
        from pyproj import Geod

        south, west, north, east = self.bounds
        if not (-85 <= south < north <= 85 and -180 <= west < east <= 180):
            raise ValueError("small non-antimeridian WGS84 bounds required")
        if not (1e-8 <= north - south <= 0.5 and 1e-8 <= east - west <= 0.5):
            raise ValueError("small bounds without world wrapping required")
        area, _ = Geod(ellps="WGS84").polygon_area_perimeter(
            [west, east, east, west], [south, south, north, north]
        )
        if abs(area) > 25_000_000:
            raise ValueError(
                "OSM online area limit is25 square kilometres; use local data"
            )
        return self

    def query(self):
        bounds = ",".join(
            format(x, ".10f").rstrip("0").rstrip(".") for x in self.bounds
        )
        select = (
            f'way["highway"]({bounds});'
            if self.role == "roads"
            else f'(way["building"]["building"!="no"]({bounds});relation["building"]["building"!="no"]({bounds}););'
        )
        return f"[out:json][timeout:{self.timeout_seconds}][maxsize:67108864];{select}out meta geom;out count;"


@dataclass(frozen=True)
class OSMAcquisition:
    path: Path
    resource: ContextResource | None
    status: str
    missing_items: list[str]
    cached: bool


class OSMProvider:
    def __init__(self, resource_root, *, transport=None):
        self.root = Path(resource_root).absolute()
        # Immutable query/snapshot digests can exceed MAX_PATH even when the
        # chosen resource directory is short. Use native extended paths for
        # filesystem I/O; registered resource paths remain relative.
        if os.name == "nt":
            value = str(self.root)
            if not value.startswith("\\\\?\\"):
                value = ("\\\\?\\UNC\\" + value[2:] if value.startswith("\\\\")
                         else "\\\\?\\" + value)
                self.root = Path(value)
        if self.root.is_symlink():
            raise ValueError("registered resource root cannot be a symlink")
        self.root.mkdir(parents=True, exist_ok=True)
        self.root = self.root.resolve(strict=True)
        self.transport = transport or OverpassHTTPTransport()
        self.endpoint = getattr(self.transport, "endpoint", "CUSTOM_TRANSPORT")
        self.cache = self.root / ".osm_cache"
        if self.cache.is_symlink():
            raise ValueError("unsafe cache root")
        self.cache.mkdir(exist_ok=True)

    def _key(self, request):
        return fingerprint(
            {
                "policy": "OSM_CONTEXT_WAYS_V1",
                "endpoint": self.endpoint,
                "request": request.to_record(),
            }
        )

    def _current(self, entry):
        with _POINTER_LOCK:
            return self._read_current(entry)

    def _read_current(self, entry):
        pointer = entry / "current.json"
        if not pointer.exists():
            return None
        if pointer.is_symlink():
            raise SceneError("INVALID_REQUEST", reason="OSM_CACHE_UNSAFE")
        digest = _read_json(pointer)["version"]
        if (
            not isinstance(digest, str)
            or len(digest) != 64
            or any(x not in "0123456789abcdef" for x in digest)
        ):
            raise SceneError("INVALID_REQUEST", reason="OSM_CACHE_UNSAFE")
        return entry / "versions" / digest

    def _load(self, path, request, key, *, source_ref, source_id, cached):
        import pyogrio

        from ..importers import require_static_database

        if path.is_symlink() or path.parent.is_symlink():
            raise SceneError("INVALID_REQUEST", reason="OSM_CACHE_UNSAFE")
        manifest_path = path / "asset_manifest.json"
        if manifest_path.is_symlink():
            raise SceneError("INVALID_REQUEST", reason="OSM_CACHE_UNSAFE")
        manifest = _read_json(manifest_path)
        if manifest["format_version"] != "1.0" or manifest["query_digest"] != key:
            raise SceneError("VERSION_CONFLICT", reason="OSM_CACHE_QUERY_MISMATCH")
        names = set(manifest["files"])
        if (
            names - {"response.json", "acquisition.json", "NOTICE.txt", "context.gpkg"}
            or not {"response.json", "acquisition.json", "NOTICE.txt"} <= names
        ):
            raise SceneError("INVALID_REQUEST", reason="OSM_CACHE_FILES_INVALID")
        for name, item in manifest["files"].items():
            file = path / name
            if (
                file.is_symlink()
                or _sha(file) != item["sha256"]
                or file.stat().st_size != item["size"]
            ):
                raise SceneError("INVALID_REQUEST", reason="OSM_CACHE_HASH_MISMATCH")
            require_static_database(file)
        if (path / "response.json").stat().st_size > request.max_response_bytes:
            raise SceneError("IMPORT_FAILED", reason="OSM_RESPONSE_LIMIT")
        body = (path / "response.json").read_bytes()
        if hashlib.sha256(body).hexdigest() != path.name:
            raise SceneError("INVALID_REQUEST", reason="OSM_CACHE_BODY_MISMATCH")
        rows, losses, captured, count = interpret(body, request)
        info = _read_json(path / "acquisition.json")
        timestamp(info["downloaded_at"])
        if (path / "NOTICE.txt").read_text(
            encoding="utf-8"
        ) != f"{ATTRIBUTION}\n{LICENSE}\n{LICENSE_URL}\n":
            raise SceneError("INVALID_REQUEST", reason="OSM_CACHE_ATTRIBUTION_MISMATCH")
        expected = {
            "provider": "OSM_OVERPASS",
            "policy": "OSM_CONTEXT_WAYS_V1",
            "endpoint": self.endpoint,
            "query": request.query(),
            "request": request.to_record(),
            "upstream_snapshot_at": captured,
            "element_count": count,
            "imported_count": len(rows),
            "missing_items": losses,
            "license": LICENSE,
            "license_url": LICENSE_URL,
            "attribution": ATTRIBUTION,
        }
        if {k: v for k, v in info.items() if k != "downloaded_at"} != expected:
            raise SceneError("INVALID_REQUEST", reason="OSM_CACHE_METADATA_MISMATCH")
        if rows:
            frame = pyogrio.read_dataframe(path / "context.gpkg", layer="context")
            if (
                frame.crs is None
                or frame.crs.to_epsg() != 4326
                or len(frame) != len(rows)
            ):
                raise SceneError(
                    "INVALID_REQUEST", reason="OSM_CACHE_PROJECTION_MISMATCH"
                )
            actual = {str(row.osm_id): row for _, row in frame.iterrows()}
            if len(actual) != len(rows):
                raise SceneError(
                    "INVALID_REQUEST", reason="OSM_CACHE_PROJECTION_MISMATCH"
                )
            for row in rows:
                other = actual.get(row["osm_id"])
                if (
                    other is None
                    or any(
                        json_value(other[name]) != value
                        for name, value in row.items()
                        if name != "geometry"
                    )
                    or not row["geometry"].equals_exact(other.geometry, 0)
                ):
                    raise SceneError(
                        "INVALID_REQUEST", reason="OSM_CACHE_PROJECTION_MISMATCH"
                    )
            resource = ContextResource(
                source_ref=source_ref,
                source_id=source_id,
                path=(path / "context.gpkg").relative_to(self.root).as_posix(),
                layer="context",
                role=request.role,
                identity_field="osm_id",
                input_role="PUBLIC_CONTEXT",
                license=LICENSE,
                captured_at=captured,
                attachments=[
                    "response.json",
                    "acquisition.json",
                    "NOTICE.txt",
                    "asset_manifest.json",
                ],
                acquisition=info,
                missing_items=losses,
                sample_kind=request.sample_kind,
            )
        else:
            if "context.gpkg" in names:
                raise SceneError(
                    "INVALID_REQUEST", reason="OSM_CACHE_PROJECTION_MISMATCH"
                )
            resource = None
        status = (
            ("PARTIAL" if losses else "READY")
            if rows
            else ("UNSUPPORTED" if count else "EMPTY")
        )
        return OSMAcquisition(path, resource, status, losses, cached)

    def acquire(
        self, request, *, source_ref, source_id, mode="PREFER_CACHE", cancelled=None
    ):
        from pyogrio.errors import DataLayerError, DataSourceError
        from shapely.errors import ShapelyError

        try:
            return self._acquire(
                request,
                source_ref=source_ref,
                source_id=source_id,
                mode=mode,
                cancelled=cancelled,
            )
        except SceneError:
            raise
        except (
            OSError,
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            RecursionError,
            DataLayerError,
            DataSourceError,
            ShapelyError,
        ) as exc:
            raise SceneError(
                "IMPORT_FAILED",
                reason="OSM_ACQUISITION_FAILED",
                local_import_available=True,
            ) from exc

    def _acquire(
        self, request, *, source_ref, source_id, mode="PREFER_CACHE", cancelled=None
    ):
        request = OSMRequest.model_validate(request.to_record())
        if (
            not isinstance(source_id, UUID)
            or not isinstance(source_ref, str)
            or not source_ref.strip()
            or mode not in {"PREFER_CACHE", "REFRESH", "OFFLINE"}
        ):
            raise ValueError(
                "trusted registered source identity and cache mode required"
            )
        check_cancelled(cancelled)
        key = self._key(request)
        entry = self.cache / key
        if entry.is_symlink() or (entry / "versions").is_symlink():
            raise SceneError("INVALID_REQUEST", reason="OSM_CACHE_UNSAFE")
        entry.mkdir(exist_ok=True)
        current = self._current(entry)
        if current is not None and mode != "REFRESH":
            return self._load(
                current,
                request,
                key,
                source_ref=source_ref,
                source_id=source_id,
                cached=True,
            )
        if mode == "OFFLINE":
            raise SceneError(
                "IMPORT_FAILED",
                reason="OSM_CACHE_UNAVAILABLE",
                local_import_available=True,
            )
        try:
            body = self.transport.fetch(
                request.query(),
                timeout_seconds=request.timeout_seconds,
                max_response_bytes=request.max_response_bytes,
                cancelled=cancelled,
            )
            check_cancelled(cancelled)
            if not isinstance(body, bytes) or len(body) > request.max_response_bytes:
                raise SceneError("IMPORT_FAILED", reason="OSM_RESPONSE_LIMIT")
            rows, losses, captured, count = interpret(body, request)
        except SceneError as exc:
            if exc.code == "CANCELLED":
                raise
            raise SceneError(
                exc.code,
                **{
                    **exc.details,
                    "local_import_available": True,
                    "cached_snapshot_available": current is not None,
                },
            ) from exc
        digest = hashlib.sha256(body).hexdigest()
        versions = entry / "versions"
        versions.mkdir(exist_ok=True)
        destination = versions / digest
        if not destination.exists():
            import geopandas as gpd

            with tempfile.TemporaryDirectory(
                prefix=".osm-build-", dir=entry
            ) as temporary:
                path = Path(temporary) / digest
                path.mkdir()
                (path / "response.json").write_bytes(body)
                info = {
                    "provider": "OSM_OVERPASS",
                    "policy": "OSM_CONTEXT_WAYS_V1",
                    "endpoint": self.endpoint,
                    "query": request.query(),
                    "request": request.to_record(),
                    "upstream_snapshot_at": captured,
                    "downloaded_at": datetime.now(timezone.utc).isoformat(),
                    "element_count": count,
                    "imported_count": len(rows),
                    "missing_items": losses,
                    "license": LICENSE,
                    "license_url": LICENSE_URL,
                    "attribution": ATTRIBUTION,
                }
                _json(path / "acquisition.json", info)
                (path / "NOTICE.txt").write_text(
                    f"{ATTRIBUTION}\n{LICENSE}\n{LICENSE_URL}\n", encoding="utf-8"
                )
                if rows:
                    gpd.GeoDataFrame(
                        rows, geometry="geometry", crs="EPSG:4326"
                    ).to_file(path / "context.gpkg", layer="context", driver="GPKG")
                _json(
                    path / "asset_manifest.json",
                    {
                        "format_version": "1.0",
                        "query_digest": key,
                        "files": {
                            p.name: {"sha256": _sha(p), "size": p.stat().st_size}
                            for p in path.iterdir()
                            if p.is_file()
                        },
                    },
                )
                check_cancelled(cancelled)
                if not destination.exists():
                    try:
                        os.rename(path, destination)
                    except FileExistsError:
                        # Another writer published the same body. Never overwrite
                        # its immutable files; the common loader verifies them.
                        if not destination.is_dir():
                            raise
        loaded = self._load(
            destination,
            request,
            key,
            source_ref=source_ref,
            source_id=source_id,
            cached=False,
        )
        check_cancelled(cancelled)
        pointer = entry / "current.json"
        if pointer.is_symlink():
            raise SceneError("INVALID_REQUEST", reason="OSM_CACHE_UNSAFE")
        staged = entry / (".current-" + uuid4().hex + ".json")
        try:
            _json(
                staged,
                {
                    "version": digest,
                    "last_checked_at": datetime.now(timezone.utc).isoformat(),
                },
            )
            with _POINTER_LOCK:
                os.replace(staged, pointer)
        finally:
            if staged.exists():
                staged.unlink()
        return loaded
