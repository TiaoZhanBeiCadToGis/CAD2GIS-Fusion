from __future__ import annotations

from dataclasses import replace
import hashlib
import json

import pytest
from shapely.geometry import Point

from cad2gis.design.drop_routing import generate_drop_scenario
from cad2gis.design.gap_analysis import analyze_engineering_gaps
from cad2gis.design.gaps import GapKind
from cad2gis.design.qgis_adapter import QgisReviewRequest
from cad2gis.design.session import PersistentReviewSession
from cad2gis.design.versioning import (
    DesignVersionError,
    create_design_version,
    load_design_version,
)
from cad2gis.design.writers import load_candidate_package, write_candidate_package

from .test_network_graph import routing_profile, supported_package


def _sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


def _review_request(scenario, candidate_id):
    return QgisReviewRequest(
        scenario_id=scenario.scenario_id,
        candidate_id=candidate_id,
        action="ACCEPT",
        actor="TL",
        reason="Evidence, route, and resource budget reviewed.",
        expected_input_version=scenario.input_version,
        expected_rule_version=scenario.rule_version,
    )


def _two_candidate_package(tmp_path, *, dependency=False):
    facts = supported_package()
    source = tmp_path / "facts.gpkg"
    source.write_bytes(b"immutable synthetic fact snapshot")
    source_digest = _sha256(source)
    frozen_gpkg = replace(
        facts.manifest.files[0],
        reference="facts.gpkg",
        path=source,
        sha256=source_digest,
        size_bytes=source.stat().st_size,
    )
    facts = replace(
        facts,
        manifest=replace(facts.manifest, files=(frozen_gpkg,)),
    )
    facts.layers["BOITE"].loc[0, "AVAILABLE_PORTS"] = 2
    premises = facts.layers["IMB"]
    premises.loc[len(premises)] = {
        "CODE": "I-2",
        "HANDLE": "HI-2",
        "BPE_CODE": "B-1",
        "BPE_CODE_STATUS": "CONFIRMED_SERVICE_RELATION",
        "RACCORDEMENT": "AERIEN",
        "geometry": Point(10, -2),
    }
    profile = routing_profile()
    inventory = analyze_engineering_gaps(facts, profile)
    gaps = [gap for gap in inventory.gaps if gap.kind is GapKind.UNCONNECTED_PREMISE]
    scenario = generate_drop_scenario(
        facts, inventory, [gap.gap_id for gap in gaps], profile
    )
    first, second = scenario.candidate_objects
    if dependency:
        first.source_objects.append(second.candidate_id)
    directory = tmp_path / "candidate-package"
    write_candidate_package(
        [scenario], directory, sample_kind="SYNTHETIC_TEST", output_crs="EPSG:32631"
    )
    journal = tmp_path / "review-journal.json"
    return source, directory, journal, scenario, first, second


def _approve(candidate_path, journal, scenario, *candidate_ids):
    session = PersistentReviewSession.open(candidate_path, journal)
    transactions = []
    for candidate_id in candidate_ids:
        revision = session.summary()["revisions"][scenario.scenario_id]
        transactions.append(
            session.apply(
                _review_request(scenario, candidate_id), expected_revision=revision
            )
        )
    return transactions


def _candidate_ids(package):
    return {
        item.candidate_id
        for scenario in package.scenarios
        for item in [*scenario.candidate_objects, *scenario.candidate_relations]
    }


def test_version_contains_only_selected_approved_candidate_and_preserves_facts(
    tmp_path,
):
    source, candidate_path, journal, scenario, first, _second = _two_candidate_package(
        tmp_path
    )
    _approve(candidate_path, journal, scenario, first.candidate_id)
    before = _sha256(source)

    version = create_design_version(
        source_gpkg=source,
        candidate_package=candidate_path,
        journal_path=journal,
        selected_candidate_ids=[first.candidate_id],
        output_root=tmp_path / "versions",
        actor="TL",
    )
    approved = load_candidate_package(version.path / "approved_candidates")

    assert _candidate_ids(approved) == {first.candidate_id}
    assert approved.scenarios[0].candidate_objects[0].design_status.value == "APPROVED"
    assert version.manifest["status"] == "DESIGN_DRAFT"
    assert version.manifest["publication_status"] == "NOT_PUBLISHED"
    assert _sha256(version.path / "source_facts.gpkg") == before == _sha256(source)
    assert (version.path / "review_journal.json").read_bytes() == journal.read_bytes()
    assert load_candidate_package(version.path / "source_candidates").manifest == (
        load_candidate_package(candidate_path).manifest
    )
    assert approved.scores == {}
    assert (
        approved.scenarios[0].metadata["score_status"]
        == "NOT_RECOMPUTED_FOR_VERSION_SELECTION"
    )


def test_version_rejects_unapproved_candidate(tmp_path):
    source, candidate_path, journal, _scenario, first, _second = _two_candidate_package(
        tmp_path
    )

    with pytest.raises(DesignVersionError, match="APPROVED"):
        create_design_version(
            source_gpkg=source,
            candidate_package=candidate_path,
            journal_path=journal,
            selected_candidate_ids=[first.candidate_id],
            output_root=tmp_path / "versions",
            actor="TL",
        )


def test_version_adds_approved_dependency_and_rejects_open_dependency(tmp_path):
    source, candidate_path, journal, scenario, first, dependency = (
        _two_candidate_package(tmp_path, dependency=True)
    )
    _approve(candidate_path, journal, scenario, first.candidate_id)

    with pytest.raises(
        DesignVersionError, match="dependency.*APPROVED|APPROVED.*dependency"
    ):
        create_design_version(
            source_gpkg=source,
            candidate_package=candidate_path,
            journal_path=journal,
            selected_candidate_ids=[first.candidate_id],
            output_root=tmp_path / "versions",
            actor="TL",
        )

    _approve(candidate_path, journal, scenario, dependency.candidate_id)
    version = create_design_version(
        source_gpkg=source,
        candidate_package=candidate_path,
        journal_path=journal,
        selected_candidate_ids=[first.candidate_id],
        output_root=tmp_path / "versions",
        actor="TL",
    )
    assert _candidate_ids(
        load_candidate_package(version.path / "approved_candidates")
    ) == {
        first.candidate_id,
        dependency.candidate_id,
    }


def test_distinct_explicit_selections_with_same_closure_get_distinct_versions(tmp_path):
    source, candidate_path, journal, scenario, first, dependency = (
        _two_candidate_package(tmp_path, dependency=True)
    )
    _approve(
        candidate_path,
        journal,
        scenario,
        first.candidate_id,
        dependency.candidate_id,
    )
    common = {
        "source_gpkg": source,
        "candidate_package": candidate_path,
        "journal_path": journal,
        "output_root": tmp_path / "versions",
        "actor": "TL",
    }

    dependency_closed = create_design_version(
        selected_candidate_ids=[first.candidate_id], **common
    )
    explicitly_selected = create_design_version(
        selected_candidate_ids=[first.candidate_id, dependency.candidate_id], **common
    )

    assert dependency_closed.version_id != explicitly_selected.version_id
    assert dependency_closed.path.is_dir()
    assert explicitly_selected.path.is_dir()


def test_identical_version_request_is_idempotent_and_tampering_is_rejected(tmp_path):
    source, candidate_path, journal, scenario, first, _second = _two_candidate_package(
        tmp_path
    )
    _approve(candidate_path, journal, scenario, first.candidate_id)
    kwargs = {
        "source_gpkg": source,
        "candidate_package": candidate_path,
        "journal_path": journal,
        "selected_candidate_ids": [first.candidate_id],
        "output_root": tmp_path / "versions",
        "actor": "TL",
    }

    first_version = create_design_version(**kwargs)
    manifest_bytes = (first_version.path / "design_version_manifest.json").read_bytes()
    second_version = create_design_version(**kwargs)
    assert second_version.path == first_version.path
    assert (
        second_version.path / "design_version_manifest.json"
    ).read_bytes() == manifest_bytes

    (first_version.path / "source_facts.gpkg").write_bytes(b"tampered")
    with pytest.raises(DesignVersionError, match="hash|tamper|invalid"):
        create_design_version(**kwargs)


def test_loader_rejects_changed_approved_package_semantics_even_with_new_file_hashes(
    tmp_path,
):
    source, candidate_path, journal, scenario, first, _second = _two_candidate_package(
        tmp_path
    )
    _approve(candidate_path, journal, scenario, first.candidate_id)
    version = create_design_version(
        source_gpkg=source,
        candidate_package=candidate_path,
        journal_path=journal,
        selected_candidate_ids=[first.candidate_id],
        output_root=tmp_path / "versions",
        actor="TL",
    )
    approved_path = version.path / "approved_candidates"
    approved = load_candidate_package(approved_path)
    rewritten = tmp_path / "rewritten-approved-crs"
    write_candidate_package(
        approved.scenarios,
        rewritten,
        sample_kind=approved.sample_kind,
        output_crs="EPSG:3857",
        evidence=approved.evidence,
        scores=approved.scores,
        alternatives=approved.alternatives,
    )
    approved_path.rename(tmp_path / "original-approved-crs")
    rewritten.rename(approved_path)
    manifest_path = version.path / "design_version_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for name in (
        "approved_candidates/proposed_design.gpkg",
        "approved_candidates/design_summary.json",
        "approved_candidates/run_manifest.json",
    ):
        artifact = version.path / name
        manifest["files"][name] = {
            "sha256": _sha256(artifact),
            "size": artifact.stat().st_size,
        }
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    with pytest.raises(
        DesignVersionError, match="approved|content|semantic|provenance"
    ):
        load_design_version(version.path)


def test_version_rejects_empty_or_unknown_selection(tmp_path):
    source, candidate_path, journal, scenario, first, _second = _two_candidate_package(
        tmp_path
    )
    _approve(candidate_path, journal, scenario, first.candidate_id)
    common = {
        "source_gpkg": source,
        "candidate_package": candidate_path,
        "journal_path": journal,
        "output_root": tmp_path / "versions",
        "actor": "TL",
    }

    with pytest.raises(DesignVersionError, match="selected_candidate_ids"):
        create_design_version(selected_candidate_ids=[], **common)
    with pytest.raises(DesignVersionError, match="unknown"):
        create_design_version(selected_candidate_ids=["CAND-UNKNOWN"], **common)


def test_version_rejects_a_different_fact_geopackage(tmp_path):
    source, candidate_path, journal, scenario, first, _second = _two_candidate_package(
        tmp_path
    )
    _approve(candidate_path, journal, scenario, first.candidate_id)
    other = tmp_path / "other.gpkg"
    other.write_bytes(source.read_bytes() + b"different")

    with pytest.raises(DesignVersionError, match="source.*hash|fact.*source"):
        create_design_version(
            source_gpkg=other,
            candidate_package=candidate_path,
            journal_path=journal,
            selected_candidate_ids=[first.candidate_id],
            output_root=tmp_path / "versions",
            actor="TL",
        )


def test_source_change_during_version_write_aborts_without_publishing(
    tmp_path, monkeypatch
):
    source, candidate_path, journal, scenario, first, _second = _two_candidate_package(
        tmp_path
    )
    _approve(candidate_path, journal, scenario, first.candidate_id)
    import cad2gis.design.versioning as versioning

    copyfile = versioning.shutil.copyfile

    def mutate_after_copy(source_path, destination_path):
        result = copyfile(source_path, destination_path)
        if str(source_path) == str(source):
            source.write_bytes(b"source changed during copy")
        return result

    monkeypatch.setattr(versioning.shutil, "copyfile", mutate_after_copy)
    output_root = tmp_path / "versions"

    with pytest.raises(DesignVersionError, match="SOURCE_FACTS_CHANGED"):
        create_design_version(
            source_gpkg=source,
            candidate_package=candidate_path,
            journal_path=journal,
            selected_candidate_ids=[first.candidate_id],
            output_root=output_root,
            actor="TL",
        )

    assert not output_root.exists() or not any(
        item.name.startswith("DVER-") for item in output_root.iterdir()
    )


def test_review_undo_during_version_write_aborts_before_publish(tmp_path, monkeypatch):
    source, candidate_path, journal, scenario, first, _second = _two_candidate_package(
        tmp_path
    )
    accepted = _approve(candidate_path, journal, scenario, first.candidate_id)[0]
    import cad2gis.design.versioning as versioning

    real_write = versioning.write_candidate_package
    mutated = False

    def write_then_undo(*args, **kwargs):
        nonlocal mutated
        result = real_write(*args, **kwargs)
        if not mutated:
            mutated = True
            live = PersistentReviewSession.open(candidate_path, journal)
            live.apply(
                QgisReviewRequest(
                    scenario_id=scenario.scenario_id,
                    candidate_id=first.candidate_id,
                    action="UNDO",
                    actor="TL",
                    reason="Concurrent reviewer withdrew approval.",
                    decision_id=accepted["decision_id"],
                    expected_input_version=scenario.input_version,
                    expected_rule_version=scenario.rule_version,
                ),
                expected_revision=1,
            )
        return result

    monkeypatch.setattr(versioning, "write_candidate_package", write_then_undo)
    output_root = tmp_path / "versions"

    with pytest.raises(DesignVersionError, match="REVIEW_SOURCE_CHANGED|journal"):
        create_design_version(
            source_gpkg=source,
            candidate_package=candidate_path,
            journal_path=journal,
            selected_candidate_ids=[first.candidate_id],
            output_root=output_root,
            actor="TL",
        )

    assert not any(item.name.startswith("DVER-") for item in output_root.iterdir())


def test_invalid_staging_tree_is_rejected_before_publish(tmp_path, monkeypatch):
    source, candidate_path, journal, scenario, first, _second = _two_candidate_package(
        tmp_path
    )
    _approve(candidate_path, journal, scenario, first.candidate_id)
    import cad2gis.design.versioning as versioning

    real_write = versioning.write_candidate_package

    def write_then_corrupt(*args, **kwargs):
        result = real_write(*args, **kwargs)
        output = versioning.Path(args[1])
        (output / "design_summary.json").write_text("{}\n", encoding="utf-8")
        return result

    monkeypatch.setattr(versioning, "write_candidate_package", write_then_corrupt)
    output_root = tmp_path / "versions"

    with pytest.raises(DesignVersionError, match="VERSION_INVALID|hash"):
        create_design_version(
            source_gpkg=source,
            candidate_package=candidate_path,
            journal_path=journal,
            selected_candidate_ids=[first.candidate_id],
            output_root=output_root,
            actor="TL",
        )

    assert not any(item.name.startswith("DVER-") for item in output_root.iterdir())


def test_output_root_symlink_is_rejected(tmp_path):
    source, candidate_path, journal, scenario, first, _second = _two_candidate_package(
        tmp_path
    )
    _approve(candidate_path, journal, scenario, first.candidate_id)
    outside = tmp_path / "outside"
    outside.mkdir()
    linked = tmp_path / "linked-versions"
    try:
        linked.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("OS does not grant directory symlink creation permission")

    with pytest.raises(DesignVersionError, match="OUTPUT_ROOT_UNSAFE|symlink|outside"):
        create_design_version(
            source_gpkg=source,
            candidate_package=candidate_path,
            journal_path=journal,
            selected_candidate_ids=[first.candidate_id],
            output_root=linked,
            actor="TL",
        )

    assert list(outside.iterdir()) == []


def test_output_root_must_remain_within_allowed_job_directory(tmp_path):
    source, candidate_path, journal, scenario, first, _second = _two_candidate_package(
        tmp_path
    )
    _approve(candidate_path, journal, scenario, first.candidate_id)
    job_root = tmp_path / "job"
    job_root.mkdir()
    outside = tmp_path / "outside-versions"

    with pytest.raises(DesignVersionError, match="OUTPUT_ROOT_UNSAFE|outside"):
        create_design_version(
            source_gpkg=source,
            candidate_package=candidate_path,
            journal_path=journal,
            selected_candidate_ids=[first.candidate_id],
            output_root=outside,
            actor="TL",
            allowed_root=job_root,
        )
    assert not outside.exists()


def test_output_root_must_be_a_strict_child_of_allowed_job_directory(tmp_path):
    source, candidate_path, journal, scenario, first, _second = (
        _two_candidate_package(tmp_path)
    )
    _approve(candidate_path, journal, scenario, first.candidate_id)
    job_root = tmp_path / "job"
    job_root.mkdir()

    with pytest.raises(DesignVersionError, match="OUTPUT_ROOT_UNSAFE|strict child"):
        create_design_version(
            source_gpkg=source,
            candidate_package=candidate_path,
            journal_path=journal,
            selected_candidate_ids=[first.candidate_id],
            output_root=job_root,
            actor="TL",
            allowed_root=job_root,
        )


def test_concurrent_identical_publish_returns_valid_winner(tmp_path, monkeypatch):
    source, candidate_path, journal, scenario, first, _second = _two_candidate_package(
        tmp_path
    )
    _approve(candidate_path, journal, scenario, first.candidate_id)
    import cad2gis.design.versioning as versioning

    rename = versioning.Path.rename
    raced = False

    def publish_winner_then_fail(path, target):
        nonlocal raced
        target = versioning.Path(target)
        if not raced and path.name.startswith("DVER-") and target.name == path.name:
            raced = True
            versioning.shutil.copytree(path, target)
            raise FileExistsError("simulated concurrent winner")
        return rename(path, target)

    monkeypatch.setattr(versioning.Path, "rename", publish_winner_then_fail)

    version = create_design_version(
        source_gpkg=source,
        candidate_package=candidate_path,
        journal_path=journal,
        selected_candidate_ids=[first.candidate_id],
        output_root=tmp_path / "versions",
        actor="TL",
    )

    assert raced is True
    assert version.path.is_dir()
    assert version.manifest["included_candidate_ids"] == [first.candidate_id]


def test_loader_recomputes_dependency_closure_from_copied_review_sources(tmp_path):
    source, candidate_path, journal, scenario, first, second = _two_candidate_package(
        tmp_path
    )
    _approve(candidate_path, journal, scenario, first.candidate_id)
    version = create_design_version(
        source_gpkg=source,
        candidate_package=candidate_path,
        journal_path=journal,
        selected_candidate_ids=[first.candidate_id],
        output_root=tmp_path / "versions",
        actor="TL",
    )

    copied_source = load_candidate_package(version.path / "source_candidates")
    copied_source.scenarios[0].candidate_objects[0].source_objects.append(
        second.candidate_id
    )
    rewritten_source = tmp_path / "rewritten-source"
    write_candidate_package(
        copied_source.scenarios,
        rewritten_source,
        sample_kind=copied_source.sample_kind,
        output_crs=copied_source.output_crs,
        evidence=copied_source.evidence,
        scores=copied_source.scores,
        alternatives=copied_source.alternatives,
    )
    rewritten_journal = tmp_path / "rewritten-journal.json"
    rewritten_session = PersistentReviewSession.open(
        rewritten_source, rewritten_journal
    )
    rewritten_session.apply(
        _review_request(copied_source.scenarios[0], first.candidate_id),
        expected_revision=0,
    )

    copied_approved = load_candidate_package(version.path / "approved_candidates")
    copied_approved.scenarios[0].candidate_objects[0].source_objects.append(
        second.candidate_id
    )
    rewritten_approved = tmp_path / "rewritten-approved"
    write_candidate_package(
        copied_approved.scenarios,
        rewritten_approved,
        sample_kind=copied_approved.sample_kind,
        output_crs=copied_approved.output_crs,
        evidence=copied_approved.evidence,
        scores=copied_approved.scores,
        alternatives=copied_approved.alternatives,
    )

    original_source = version.path / "source_candidates"
    original_approved = version.path / "approved_candidates"
    original_journal = version.path / "review_journal.json"
    original_source.rename(tmp_path / "original-source")
    rewritten_source.rename(original_source)
    original_approved.rename(tmp_path / "original-approved")
    rewritten_approved.rename(original_approved)
    original_journal.rename(tmp_path / "original-journal.json")
    rewritten_journal.rename(original_journal)

    manifest_path = version.path / "design_version_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["candidate_package_identity"] = rewritten_session.package_identity
    manifest["review_journal_sha256"] = _sha256(original_journal)
    for name in manifest["files"]:
        artifact = version.path / name
        manifest["files"][name] = {
            "sha256": _sha256(artifact),
            "size": artifact.stat().st_size,
        }
    identity_payload = {
        "source_gpkg_sha256": manifest["source_gpkg_sha256"],
        "candidate_package_identity": manifest["candidate_package_identity"],
        "review_journal_sha256": manifest["review_journal_sha256"],
        "input_versions": manifest["input_versions"],
        "rule_versions": manifest["rule_versions"],
        "included_candidate_ids": manifest["included_candidate_ids"],
    }
    encoded = json.dumps(
        identity_payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    tampered_id = "DVER-" + hashlib.sha256(encoded).hexdigest().upper()
    tampered_id = tampered_id[:29]
    manifest["version_id"] = tampered_id
    manifest_path.write_text(
        json.dumps(
            manifest,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
            allow_nan=False,
        )
        + "\n",
        encoding="utf-8",
    )
    tampered_path = version.path.parent / tampered_id
    version.path.rename(tampered_path)

    with pytest.raises(
        DesignVersionError, match="reviewed selection|DEPENDENCY_NOT_APPROVED"
    ):
        load_design_version(tampered_path)
