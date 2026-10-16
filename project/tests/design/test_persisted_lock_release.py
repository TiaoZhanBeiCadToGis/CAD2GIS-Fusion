"""Release is an owner-bound journal event; it never approves a candidate."""

from copy import deepcopy

import pytest

from cad2gis.design.review import ReviewError, ReviewService
from cad2gis.scene.models import fingerprint
from tests.design.test_review import candidate, relation, request, scenario


def locked():
    source = scenario(
        objects=[candidate(), candidate("cable")], relations=[relation()]
    )
    lock = {
        "actor": "original-owner", "reason": "Survey-confirmed location",
        "stage_run_id": "SR-" + "1" * 20,
        "value_digest": fingerprint(source.candidate_objects[0].to_record()),
    }
    source.metadata["staged_manual_locks"] = {"box": lock}
    return source, lock


def unlock(lock, **changes):
    return request(
        "UNLOCK", actor="original-owner", lock_digest=fingerprint(lock), **changes
    )


def test_release_keeps_candidate_values_and_records_original_lock_proof():
    source, lock = locked()
    service = ReviewService([source])
    preview = service.preview(unlock(lock))
    assert service.revision("synthetic") == 0
    assert service.scenario("synthetic").to_record() == source.to_record()
    transaction = service.apply(unlock(lock), expected_revision=0)
    assert transaction["before"]["candidate_objects"] == transaction["after"]["candidate_objects"]
    assert transaction["after"] == preview["after"]
    assert transaction["after"]["metadata"]["staged_manual_locks"] == {}
    release = transaction["after"]["metadata"]["staged_lock_releases"][-1]
    assert release["lock"] == lock
    assert release["lock_digest"] == fingerprint(lock)
    assert release["actor"] == "original-owner"
    assert transaction["decisions"] == []
    assert transaction["requires_revalidation"] is True
    assert set(transaction["affected_object_ids"]) == {"box", "cable", "link"}


def test_non_owner_cannot_release_even_with_exact_lock_proof():
    source, lock = locked()
    service = ReviewService([source])
    intent = unlock(lock)
    intent.actor = "another-designer"
    with pytest.raises(ReviewError) as error:
        service.apply(intent, expected_revision=0)
    assert error.value.code == "REVIEW_LOCK_OWNER_CONFLICT"
    assert service.scenario("synthetic").to_record() == source.to_record()
    assert service.history("synthetic") == []


def test_stale_lock_digest_cannot_release_current_origin():
    source, lock = locked()
    service = ReviewService([source])
    intent = unlock(lock)
    intent.lock_digest = "0" * 64
    with pytest.raises(ReviewError) as error:
        service.preview(intent)
    assert error.value.code == "REVIEW_LOCK_CHANGED"


def test_lock_value_mismatch_is_refused_without_discarding_lock():
    source, lock = locked()
    source.candidate_objects[0].attributes["CAPACITE"] = 999
    service = ReviewService([source])
    with pytest.raises(ReviewError) as error:
        service.preview(unlock(lock))
    assert error.value.code == "REVIEW_LOCK_VALUE_CHANGED"
    assert service.revision("synthetic") == 0


def test_release_replays_before_subsequent_review_after_restart():
    source, lock = locked()
    service = ReviewService([source])
    released = service.apply(unlock(lock), expected_revision=0)
    rejected = service.apply(request("REJECT"), expected_revision=1)
    reopened = ReviewService([source])
    assert reopened.restore(released) == released
    assert reopened.restore(rejected) == rejected
    assert reopened.scenario("synthetic").to_record() == service.scenario("synthetic").to_record()
    assert reopened.revision("synthetic") == 2


def test_owner_undo_restores_lock_and_other_actor_cannot_undo_release():
    source, lock = locked()
    service = ReviewService([source])
    released = service.apply(unlock(lock), expected_revision=0)
    other = request("UNDO", decision_id=released["decision_id"])
    with pytest.raises(ReviewError) as error:
        service.preview(other)
    assert error.value.code == "REVIEW_LOCK_OWNER_CONFLICT"
    undone = service.apply(request(
        "UNDO", actor="original-owner", decision_id=released["decision_id"]
    ), expected_revision=1)
    assert undone["after"]["metadata"]["staged_manual_locks"] == {"box": lock}
    with pytest.raises(ReviewError) as error:
        service.preview(request("REJECT"))
    assert error.value.code == "REVIEW_LOCK_CONFLICT"
    replay = ReviewService([source])
    replay.restore(released)
    replay.restore(undone)
    assert replay.scenario("synthetic").to_record() == source.to_record()


def test_replay_cannot_forge_a_different_original_lock_source():
    source, lock = locked()
    service = ReviewService([source])
    released = service.apply(unlock(lock), expected_revision=0)
    tampered = deepcopy(released)
    tampered["after"]["metadata"]["staged_lock_releases"][-1]["lock"]["actor"] = "forged"
    replay = ReviewService([source])
    with pytest.raises(ReviewError):
        replay.restore(tampered)
    assert replay.revision("synthetic") == 0
    assert replay.scenario("synthetic").to_record() == source.to_record()


def test_legacy_request_records_stay_unchanged_and_release_proof_is_explicit():
    assert "lock_digest" not in request("ACCEPT").to_record()
    _, lock = locked()
    intent = unlock(lock)
    assert intent.to_record()["lock_digest"] == fingerprint(lock)
    with pytest.raises((ValueError, ReviewError)):
        request("ACCEPT", lock_digest=fingerprint(lock))


def test_second_release_is_not_a_silent_noop_without_a_managed_receipt():
    source, lock = locked()
    service = ReviewService([source])
    service.apply(unlock(lock), expected_revision=0)
    with pytest.raises(ReviewError) as error:
        service.apply(unlock(lock), expected_revision=1)
    assert error.value.code == "REVIEW_LOCK_NOT_FOUND"
    assert service.revision("synthetic") == 1


@pytest.mark.parametrize('action', ['ACCEPT', 'NEEDS_INFORMATION'])
def test_persisted_lock_cannot_be_made_stale_by_review_status_changes(action):
    source, lock = locked()
    service = ReviewService([source])
    extras = {'missing_information': ['Field inspection'], 'responsible_role': 'ENGINEER'} if action == 'NEEDS_INFORMATION' else {}
    with pytest.raises(ReviewError) as error:
        service.apply(request(action, **extras), expected_revision=0)
    assert error.value.code == 'REVIEW_LOCK_CONFLICT'
    assert service.revision('synthetic') == 0
    assert service.preview(unlock(lock))['after']['metadata']['staged_manual_locks'] == {}


@pytest.mark.parametrize('index', [0, 1])
def test_original_valid_legacy_locked_status_journal_remains_readable(index):
    import json
    from pathlib import Path

    from cad2gis.design.models import Scenario
    records = json.loads((Path(__file__).parent / 'fixtures/legacy_locked_status_transactions.json').read_text(encoding='utf-8'))
    assert records['source_commit'] == '0920a1900cdca41132974dafd739a8cfd5ada553'
    row = records['examples'][index]
    service = ReviewService([Scenario.from_record(row['source'])])
    assert service.restore(row['transaction']) == row['transaction']
    assert service.scenario('synthetic').to_record() == row['transaction']['after']
    assert service.revision('synthetic') == 1
