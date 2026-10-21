import json
import os
from pathlib import Path
from uuid import UUID

import pytest
from tests.scene.test_local_scene import PROJECT, SCENE


def api():
    try:
        from cad2gis.scene.providers.osm import (
            OSMProvider,
            OSMRequest,
            OverpassHTTPTransport,
        )
    except ImportError:
        pytest.fail("bounded OSM context provider missing")
    return OSMProvider, OSMRequest, OverpassHTTPTransport


def response(*, role="roads", remark=None, closed=True, relation=False):
    element = {
        "type": "way",
        "id": 11,
        "version": 3,
        "timestamp": "2026-10-14T00:00:00Z",
        "nodes": [1, 2, 3, 1] if closed else [1, 2],
        "tags": {
            "highway": "residential",
            "name": "Synthetic road",
            "vendor": "FUTURE_VALUE",
        },
        "geometry": [
            {"lat": 0, "lon": 0},
            {"lat": 0, "lon": 0.001},
            {"lat": 0.001, "lon": 0.001},
            {"lat": 0, "lon": 0},
        ]
        if closed
        else [{"lat": 0, "lon": 0}, {"lat": 0, "lon": 0.001}],
    }
    if role == "buildings":
        element["tags"] = {
            "building": "yes",
            "name": "Synthetic building",
            "vendor": "FUTURE_VALUE",
        }
    elements = [element]
    if relation:
        elements.append(
            {
                "type": "relation",
                "id": 12,
                "version": 1,
                "tags": {"type": "multipolygon", "building": "yes"},
                "members": [],
            }
        )
    elements.append(
        {
            "type": "count",
            "id": 0,
            "tags": {
                "nodes": "0",
                "ways": "1",
                "relations": "1" if relation else "0",
                "total": str(len(elements)),
            },
        }
    )
    result = {
        "version": 0.6,
        "generator": "Synthetic Overpass fixture",
        "osm3s": {
            "timestamp_osm_base": "2026-10-15T00:00:00Z",
            "copyright": "OpenStreetMap contributors",
        },
        "elements": elements,
    }
    if remark:
        result["remark"] = remark
    return json.dumps(result).encode()


class Transport:
    def __init__(self, body):
        self.body = body
        self.calls = []

    def fetch(self, query, **kwargs):
        self.calls.append(query)
        if isinstance(self.body, Exception):
            raise self.body
        return self.body


def request(role="roads", **kwargs):
    return api()[1](
        bounds=(0, 0, 0.002, 0.002), role=role, sample_kind="SYNTHETIC_TEST", **kwargs
    )


def acquire(provider, req=None, mode="PREFER_CACHE"):
    return provider.acquire(
        req or request(), source_ref="osm-roads", source_id=UUID(int=201), mode=mode
    )


@pytest.mark.skipif(os.name != "nt", reason="Windows extended filesystem paths")
def test_windows_deep_cache_keeps_verified_snapshot_available_offline(tmp_path):
    root = tmp_path.joinpath(*["nested-" + "x" * 50] * 4)
    transport = Transport(response(closed=False))
    provider = api()[0](root, transport=transport)
    downloaded = acquire(provider)
    assert downloaded.status == "READY"
    assert len(str(downloaded.path / "asset_manifest.json")) > 260
    assert (downloaded.path / "response.json").read_bytes() == transport.body
    cached = acquire(api()[0](root, transport=Transport(AssertionError("offline"))),
                     mode="OFFLINE")
    assert cached.cached and cached.path == downloaded.path
    assert cached.resource == downloaded.resource


@pytest.mark.skipif(os.name != "nt", reason="Windows extended filesystem paths")
@pytest.mark.parametrize("extended_root", [False, True])
@pytest.mark.parametrize("extended_scratch", [False, True])
def test_windows_path_prefix_cannot_put_scratch_inside_sources(
    tmp_path, extended_root, extended_scratch,
):
    from cad2gis.scene.service import SceneService

    normal = tmp_path / "resources"
    provider = api()[0](normal, transport=Transport(response()))
    scratch = normal / "scratch"
    if extended_scratch:
        scratch = Path("\\\\?\\" + str(scratch))
    with pytest.raises(ValueError, match="outside registered sources"):
        SceneService(
            PROJECT, SCENE, provider.root if extended_root else normal, [],
            project_crs="EPSG:3857", sample_kind="SYNTHETIC_TEST",
            actor_id="designer", scratch_root=scratch,
        )
    assert not (provider.root / "scratch").exists()


def test_osm_acquisition_preserves_raw_tags_license_metadata_and_offline_package(
    tmp_path,
):
    from cad2gis.scene.package import load_scene_package
    from cad2gis.scene.service import CRSDecision, SceneService

    transport = Transport(response(closed=False))
    provider = api()[0](tmp_path / "resources", transport=transport)
    downloaded = acquire(provider)
    assert downloaded.status == "READY" and downloaded.resource is not None
    assert downloaded.resource.identity_field == "osm_id"
    assert downloaded.resource.license == "ODbL-1.0"
    assert downloaded.resource.captured_at == "2026-10-15T00:00:00Z"
    assert (downloaded.path / "response.json").read_bytes() == transport.body
    assert "out count" in transport.calls[0] and "out meta geom" in transport.calls[0]
    svc = SceneService(
        PROJECT,
        SCENE,
        provider.root,
        [downloaded.resource],
        project_crs="EPSG:3857",
        sample_kind="SYNTHETIC_TEST",
        actor_id="designer",
        scratch_root=tmp_path / "scratch",
    )
    preview = svc.prepare_context(
        "osm-roads",
        "roads",
        {"name": "name"},
        CRSDecision(project_crs="EPSG:3857", confirmed=True),
    )
    assert (
        json.loads(
            next(x for x in preview.features if x.stage == "RAW").properties["osm_tags"]
        )["vendor"]
        == "FUTURE_VALUE"
    )
    assert preview.source.acquisition["attribution"] == "© OpenStreetMap contributors"
    assert preview.source.acquisition["query"] == transport.calls[0]
    result = svc.build_scene_package([preview], tmp_path / "scene")
    reloaded = load_scene_package(result.path)
    assert len(reloaded.package.context) == 2 and reloaded.package.objects == []
    assert any(p.name == "response.json" for p in (result.path / "sources").rglob("*"))


def test_cache_is_frozen_offline_and_same_response_refresh_does_not_rewrite(tmp_path):
    from tests.scene.test_local_scene import tree_hashes

    transport = Transport(response())
    provider = api()[0](tmp_path, transport=transport)
    first = acquire(provider)
    hashes = tree_hashes(first.path)
    cached = acquire(provider, mode="OFFLINE")
    assert cached.path == first.path and len(transport.calls) == 1
    assert tree_hashes(first.path) == hashes
    refreshed = acquire(provider, mode="REFRESH")
    assert refreshed.path == first.path and tree_hashes(first.path) == hashes
    assert len(transport.calls) == 2


def test_refresh_creates_new_snapshot_without_changing_old_registered_source(tmp_path):
    from tests.scene.test_local_scene import tree_hashes

    transport = Transport(response())
    provider = api()[0](tmp_path, transport=transport)
    old = acquire(provider)
    before = tree_hashes(old.path)
    changed = json.loads(transport.body)
    changed["elements"][0]["tags"]["name"] = "New label"
    transport.body = json.dumps(changed).encode()
    new = acquire(provider, mode="REFRESH")
    assert new.path != old.path and tree_hashes(old.path) == before
    assert new.resource.source_id == old.resource.source_id


@pytest.mark.parametrize(
    "problem",
    [
        "remark",
        "missing_count",
        "wrong_count",
        "duplicate_id",
        "truncated",
        "oversized",
    ],
)
def test_partial_invalid_and_oversized_responses_publish_no_valid_cache(
    tmp_path, problem
):
    from cad2gis.scene.service import SceneError

    body = response()
    record = json.loads(body)
    if problem == "remark":
        record["remark"] = "runtime error: timeout"
    elif problem == "missing_count":
        record["elements"].pop()
    elif problem == "wrong_count":
        record["elements"][-1]["tags"]["total"] = "99"
    elif problem == "duplicate_id":
        record["elements"].insert(0, record["elements"][0])
        record["elements"][-1]["tags"]["ways"] = "2"
        record["elements"][-1]["tags"]["total"] = "2"
    body = json.dumps(record).encode()
    if problem == "truncated":
        body = body[:20]
    if problem == "oversized":
        body = b" " * 2048
    provider = api()[0](tmp_path, transport=Transport(body))
    with pytest.raises(SceneError):
        acquire(
            provider,
            request(max_response_bytes=1024) if problem == "oversized" else None,
        )
    assert not list(tmp_path.rglob("current.json"))


def test_cancel_and_network_failure_offer_local_import_without_fabricating_result(
    tmp_path,
):
    from cad2gis.scene.service import SceneError

    transport = Transport(response())
    provider = api()[0](tmp_path, transport=transport)
    with pytest.raises(SceneError) as exc:
        provider.acquire(
            request(),
            source_ref="osm-roads",
            source_id=UUID(int=201),
            cancelled=lambda: True,
        )
    assert exc.value.code == "CANCELLED" and not transport.calls
    transport.body = SceneError("IMPORT_FAILED", reason="OSM_TIMEOUT")
    with pytest.raises(SceneError) as exc:
        acquire(provider)
    assert exc.value.details["local_import_available"] is True
    assert not list(tmp_path.rglob("current.json"))


def test_unsupported_building_relations_are_preserved_as_explicit_losses(tmp_path):
    provider = api()[0](
        tmp_path, transport=Transport(response(role="buildings", relation=True))
    )
    result = acquire(provider, request("buildings"))
    assert result.status == "PARTIAL"
    assert result.resource.role == "buildings"
    assert "UNSUPPORTED_BUILDING_RELATION:relation/12" in result.missing_items
    assert (
        json.loads((result.path / "response.json").read_text())["elements"][1]["type"]
        == "relation"
    )


def test_empty_query_does_not_create_a_fake_resource(tmp_path):
    record = json.loads(response())
    record["elements"] = [
        {
            "type": "count",
            "id": 0,
            "tags": {"nodes": "0", "ways": "0", "relations": "0", "total": "0"},
        }
    ]
    result = acquire(
        api()[0](tmp_path, transport=Transport(json.dumps(record).encode()))
    )
    assert result.status == "EMPTY" and result.resource is None


def test_large_or_antimeridian_aoi_is_rejected_before_network():
    for bounds in ((0, 0, 1, 1), (0, 170, 1, -170), (float("nan"), 0, 1, 1)):
        with pytest.raises(ValueError):
            api()[1](bounds=bounds, role="roads", sample_kind="SYNTHETIC_TEST")


def test_world_wrapping_box_cannot_evade_area_limit():
    with pytest.raises(ValueError):
        api()[1](
            bounds=(-0.001, -180, 0.001, 180),
            role="roads",
            sample_kind="SYNTHETIC_TEST",
        )


@pytest.mark.parametrize("damage", ["pointer", "missing_download_time", "notice"])
def test_corrupt_cache_returns_safe_domain_error(tmp_path, damage):
    from cad2gis.commands.adapters.survey import _sha
    from cad2gis.scene.package import _json
    from cad2gis.scene.service import SceneError

    provider = api()[0](tmp_path, transport=Transport(response()))
    result = acquire(provider)
    if damage == "pointer":
        next(tmp_path.rglob("current.json")).write_text(
            "invalid JSON", encoding="utf-8"
        )
    else:
        path = result.path / (
            "acquisition.json" if damage == "missing_download_time" else "NOTICE.txt"
        )
        if damage == "missing_download_time":
            info = json.loads(path.read_text(encoding="utf-8"))
            del info["downloaded_at"]
            _json(path, info)
        else:
            path.write_text("NO ATTRIBUTION", encoding="utf-8")
        manifest = json.loads(
            (result.path / "asset_manifest.json").read_text(encoding="utf-8")
        )
        manifest["files"][path.name] = {
            "sha256": _sha(path),
            "size": path.stat().st_size,
        }
        _json(result.path / "asset_manifest.json", manifest)
    with pytest.raises(SceneError):
        acquire(provider, mode="OFFLINE")


def test_concurrent_identical_downloads_converge_on_one_verified_snapshot(
    tmp_path, monkeypatch
):
    import os
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from pathlib import Path

    barrier = threading.Barrier(2)
    real_rename = os.rename

    def collide(source, target):
        if Path(target).parent.name == "versions":
            barrier.wait(timeout=10)
        return real_rename(source, target)

    monkeypatch.setattr(os, "rename", collide)
    provider = api()[0](tmp_path, transport=Transport(response()))
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(acquire, provider) for _ in range(2)]
        values = [x.result(timeout=20) for x in futures]
    assert values[0].path == values[1].path
    assert acquire(provider, mode="OFFLINE").status == "READY"


def test_bool_bounds_are_refused_and_small_coordinates_do_not_use_ql_exponents():
    with pytest.raises(ValueError):
        api()[1](
            bounds=(False, 0, 0.002, 0.002), role="roads", sample_kind="SYNTHETIC_TEST"
        )
    value = api()[1](
        bounds=(0.0000001, 0.0000001, 0.0001, 0.0001),
        role="roads",
        sample_kind="SYNTHETIC_TEST",
    )
    assert "e-" not in value.query()
