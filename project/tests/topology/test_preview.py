import hashlib
import json
from datetime import datetime, timedelta

import pytest

from cad2gis.commands.real import ReadSnapshot
from cad2gis.scene.models import fingerprint
from cad2gis.scene.service import SceneError
from cad2gis.topology.assembly import AssemblyRules
from tests.topology.test_issues import input_package, rules


def service(tmp_path):
    from cad2gis.topology.preview import NetworkPolicy, NetworkPreviewService

    snapshot = ReadSnapshot(package=input_package())
    domain = NetworkPreviewService(
        project_uuid=snapshot.package.manifest.project_uuid,
        scene_uuid=snapshot.package.manifest.scene_uuid,
        actor_id="designer",
        sample_kind="SYNTHETIC_TEST",
        scratch_root=tmp_path / "network-scratch",
        policies=[
            NetworkPolicy(
                policy_ref="reviewed-network",
                assembly_rules=AssemblyRules(
                    version="test",
                    connection_types=["CABLE_ENDPOINT", "SERVICE_ALLOCATION"],
                    root_uuids=rules().root_uuids,
                ),
                issue_rules=rules(),
            )
        ],
    )
    return domain, snapshot


def test_real_worker_preview_roundtrip_and_repeat_are_detached(tmp_path):
    domain, snapshot = service(tmp_path)
    before = snapshot.to_record()
    first = domain.prepare(snapshot, "reviewed-network")
    opened = domain.open(first.preview_id, snapshot)
    second = domain.prepare(snapshot, "reviewed-network")
    assert first.business_digest == opened.business_digest == second.business_digest
    assert first.inventory.capacity_checks[0].status == "PASS"
    assert len(first.network.proposed_relations) == 1
    assert snapshot.to_record() == before
    root = domain.scratch_root / "previews" / str(first.preview_id)
    assert (root / "worker_status.json").exists() and (root / "network.json").exists()
    assert not list((domain.scratch_root / "staging").iterdir())


@pytest.mark.parametrize("change", ["snapshot", "policy", "engine", "artifact"])
def test_stale_preview_bindings_are_refused(tmp_path, monkeypatch, change):
    domain, snapshot = service(tmp_path)
    result = domain.prepare(snapshot, "reviewed-network")
    if change == "snapshot":
        snapshot.package.revision += 1
    elif change == "policy":
        domain.policies["reviewed-network"].issue_rules.version = "changed"
    elif change == "engine":
        monkeypatch.setattr(domain, "_engine_digest", lambda: "0" * 64)
    else:
        (
            domain.scratch_root / "previews" / str(result.preview_id) / "network.json"
        ).write_text("{}", encoding="utf-8")
    with pytest.raises(SceneError):
        domain.open(result.preview_id, snapshot)


def test_repinned_inventory_cannot_claim_pass_or_invent_candidates(tmp_path):
    domain, snapshot = service(tmp_path)
    result = domain.prepare(snapshot, "reviewed-network")
    root = domain.scratch_root / "previews" / str(result.preview_id)
    inventory_path = root / "inventory.json"
    inventory = json.loads(inventory_path.read_text(encoding="utf-8"))
    inventory["validation"] = {"status": "PASS", "issue_uuids": [], "blocking_count": 0}
    inventory["missing_items"] = []
    inventory_path.write_text(json.dumps(inventory), encoding="utf-8")
    manifest_path = root / "conversion_bundle.json"
    bundle = json.loads(manifest_path.read_text(encoding="utf-8"))
    pin = next(x for x in bundle["files"] if x["path"] == "inventory.json")
    pin.update(
        sha256=hashlib.sha256(inventory_path.read_bytes()).hexdigest(),
        size_bytes=inventory_path.stat().st_size,
    )
    bundle["metadata"]["business_digest"] = fingerprint(
        {"network": result.network.to_record(), "inventory": inventory}
    )
    manifest_path.write_text(json.dumps(bundle), encoding="utf-8")
    with pytest.raises(SceneError) as exc:
        domain.open(result.preview_id, snapshot)
    assert exc.value.details["reason"] == "NETWORK_DERIVATION_MISMATCH"


def test_expiry_discard_and_other_project_ownership(tmp_path, monkeypatch):
    import cad2gis.topology.preview as module

    domain, snapshot = service(tmp_path)
    result = domain.prepare(snapshot, "reviewed-network")
    other, _ = service(tmp_path)
    other.project_uuid = snapshot.package.manifest.scene_uuid
    with pytest.raises(SceneError):
        other.discard(result.preview_id)

    class Future(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) + timedelta(hours=2)

    monkeypatch.setattr(module, "datetime", Future)
    with pytest.raises(SceneError) as exc:
        domain.open(result.preview_id, snapshot)
    assert exc.value.code == "PREVIEW_EXPIRED"
    domain.discard(result.preview_id)
    assert not list((domain.scratch_root / "previews").iterdir())


@pytest.mark.parametrize("kind", ["cancel", "timeout", "worker_failure"])
def test_failed_runs_never_publish_and_cleanup(tmp_path, kind):
    domain, snapshot = service(tmp_path)
    options = {}
    if kind == "cancel":
        options["cancelled"] = lambda: any(
            (domain.scratch_root / "staging").glob("*/worker.log")
        )
    elif kind == "timeout":
        options["timeout_seconds"] = 0.1
    else:
        snapshot.package.manifest.input_role = "HIDDEN_TRUTH"
    with pytest.raises(SceneError) as exc:
        domain.prepare(snapshot, "reviewed-network", **options)
    if kind != "worker_failure":
        assert exc.value.code == {"cancel": "CANCELLED", "timeout": "TIMEOUT"}[kind]
    assert not list((domain.scratch_root / "previews").iterdir())
    assert not list((domain.scratch_root / "staging").iterdir())


def test_unknown_policy_and_invalid_ttl_do_not_start_work(tmp_path):
    domain, snapshot = service(tmp_path)
    with pytest.raises(SceneError):
        domain.prepare(snapshot, "not-registered")
    with pytest.raises(SceneError):
        domain.prepare(snapshot, "reviewed-network", ttl_seconds=0)
    assert not list((domain.scratch_root / "staging").iterdir())
