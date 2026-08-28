from __future__ import annotations

from pathlib import Path

import pytest

from cad2gis.intake_governance import (
    apply_promotions,
    audit_intake,
    file_sha256,
    verify_promotions,
)


def test_audit_reports_exact_duplicate_without_deleting(tmp_path: Path):
    candidate = tmp_path / "work"
    canonical = tmp_path / "project" / "docs"
    candidate.mkdir()
    canonical.mkdir(parents=True)
    (candidate / "copy.xlsx").write_bytes(b"reviewed")
    (canonical / "source.xlsx").write_bytes(b"reviewed")

    records = audit_intake(tmp_path, [candidate], [canonical])

    assert records[0].status == "EXACT_DUPLICATE"
    assert records[0].canonical_matches == ("project/docs/source.xlsx",)
    assert (candidate / "copy.xlsx").is_file()


def test_promotion_requires_reviewed_predecessor_hash(tmp_path: Path):
    source = tmp_path / "work" / "new.xlsx"
    target = tmp_path / "project" / "docs" / "canonical.xlsx"
    source.parent.mkdir()
    target.parent.mkdir(parents=True)
    source.write_bytes(b"new")
    target.write_bytes(b"unexpected")
    policy = {
        "schema_version": 1,
        "promotions": [
            {
                "source": "work/new.xlsx",
                "canonical": "project/docs/canonical.xlsx",
                "sha256": file_sha256(source),
                "replaces_sha256": file_sha256(tmp_path / "work" / "new.xlsx"),
            }
        ],
    }

    records = verify_promotions(tmp_path, policy)
    assert records[0].status == "CANONICAL_CONFLICT"
    with pytest.raises(RuntimeError, match="promotion blocked"):
        apply_promotions(tmp_path, policy)
    assert target.read_bytes() == b"unexpected"


def test_promotion_is_hash_guarded_and_idempotent(tmp_path: Path):
    source = tmp_path / "work" / "new.xlsx"
    target = tmp_path / "project" / "docs" / "canonical.xlsx"
    source.parent.mkdir()
    target.parent.mkdir(parents=True)
    source.write_bytes(b"new")
    target.write_bytes(b"old")
    policy = {
        "schema_version": 1,
        "promotions": [
            {
                "source": "work/new.xlsx",
                "canonical": "project/docs/canonical.xlsx",
                "sha256": file_sha256(source),
                "replaces_sha256": file_sha256(target),
            }
        ],
    }

    first = apply_promotions(tmp_path, policy)
    second = apply_promotions(tmp_path, policy)

    assert target.read_bytes() == b"new"
    assert first[0].status == "PROMOTED_EXACT"
    assert second[0].status == "PROMOTED_EXACT"
