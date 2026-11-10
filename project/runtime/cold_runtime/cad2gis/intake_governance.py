"""Hash-based governance for GIS intake materials.

This module deliberately does not classify telecom objects or touch delivery
outputs.  It only answers two repository-maintenance questions:

* Is a file under a candidate intake root byte-identical to a canonical file?
* Is a reviewed promotion still the exact source/version that was approved?

The separation is important: deduplicating reference material must never
silently alter CAD semantics, topology, identifiers, CRS, or QGIS layers.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from pathlib import Path
import shutil
from typing import Iterable


@dataclass(frozen=True)
class IntakeRecord:
    candidate: str
    sha256: str
    size_bytes: int
    status: str
    canonical_matches: tuple[str, ...]


@dataclass(frozen=True)
class PromotionRecord:
    source: str
    canonical: str
    status: str
    sha256: str
    canonical_sha256: str | None


def file_sha256(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _files(roots: Iterable[Path]) -> list[Path]:
    result: list[Path] = []
    for root in roots:
        if root.is_file():
            result.append(root)
        elif root.is_dir():
            result.extend(path for path in root.rglob("*") if path.is_file())
    return sorted(set(result), key=lambda path: path.as_posix().casefold())


def _relative(path: Path, repository_root: Path) -> str:
    return path.resolve().relative_to(repository_root.resolve()).as_posix()


def audit_intake(
    repository_root: Path,
    candidate_roots: Iterable[Path],
    canonical_roots: Iterable[Path],
) -> list[IntakeRecord]:
    """Return deterministic, read-only hash matches for candidate files."""

    repository_root = repository_root.resolve()
    canonical_by_hash: dict[str, list[str]] = {}
    for path in _files(canonical_roots):
        digest = file_sha256(path)
        canonical_by_hash.setdefault(digest, []).append(
            _relative(path, repository_root)
        )

    records: list[IntakeRecord] = []
    for path in _files(candidate_roots):
        digest = file_sha256(path)
        matches = tuple(sorted(canonical_by_hash.get(digest, [])))
        records.append(
            IntakeRecord(
                candidate=_relative(path, repository_root),
                sha256=digest,
                size_bytes=path.stat().st_size,
                status="EXACT_DUPLICATE" if matches else "UNIQUE_PENDING_REVIEW",
                canonical_matches=matches,
            )
        )
    return records


def load_policy(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as stream:
        policy = json.load(stream)
    if policy.get("schema_version") != 1:
        raise ValueError("Unsupported GIS intake policy schema")
    return policy


def verify_promotions(repository_root: Path, policy: dict) -> list[PromotionRecord]:
    """Verify reviewed promotions without changing the filesystem."""

    root = repository_root.resolve()
    records: list[PromotionRecord] = []
    for item in policy.get("promotions", []):
        source = (root / item["source"]).resolve()
        canonical = (root / item["canonical"]).resolve()
        source.relative_to(root)
        canonical.relative_to(root)
        if not source.is_file():
            raise FileNotFoundError(source)

        digest = file_sha256(source)
        expected = str(item["sha256"]).lower()
        if digest != expected:
            status = "SOURCE_HASH_MISMATCH"
            canonical_digest = file_sha256(canonical) if canonical.is_file() else None
        elif canonical.is_file():
            canonical_digest = file_sha256(canonical)
            if canonical_digest == digest:
                status = "PROMOTED_EXACT"
            elif canonical_digest == str(item.get("replaces_sha256", "")).lower():
                status = "READY_TO_REPLACE_REVIEWED_VERSION"
            else:
                status = "CANONICAL_CONFLICT"
        else:
            canonical_digest = None
            status = "READY_TO_PROMOTE"

        records.append(
            PromotionRecord(
                source=item["source"],
                canonical=item["canonical"],
                status=status,
                sha256=digest,
                canonical_sha256=canonical_digest,
            )
        )
    return records


def apply_promotions(repository_root: Path, policy: dict) -> list[PromotionRecord]:
    """Apply only hash-verified, explicitly reviewed promotions.

    No candidate file is deleted.  A canonical file is replaced only when its
    current hash equals ``replaces_sha256`` from the policy.
    """

    before = verify_promotions(repository_root, policy)
    allowed = {"READY_TO_PROMOTE", "READY_TO_REPLACE_REVIEWED_VERSION", "PROMOTED_EXACT"}
    blocked = [record for record in before if record.status not in allowed]
    if blocked:
        details = ", ".join(f"{record.canonical}: {record.status}" for record in blocked)
        raise RuntimeError(f"GIS intake promotion blocked: {details}")

    root = repository_root.resolve()
    for record in before:
        if record.status == "PROMOTED_EXACT":
            continue
        source = (root / record.source).resolve()
        target = (root / record.canonical).resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(f".{target.name}.intake.tmp")
        shutil.copy2(source, temporary)
        if file_sha256(temporary) != record.sha256:
            temporary.unlink(missing_ok=True)
            raise RuntimeError(f"Copied GIS intake hash mismatch: {target}")
        temporary.replace(target)

    return verify_promotions(repository_root, policy)


def serialise_report(
    intake: Iterable[IntakeRecord],
    promotions: Iterable[PromotionRecord],
) -> dict:
    intake_items = [asdict(record) for record in intake]
    promotion_items = [asdict(record) for record in promotions]
    return {
        "schema_version": 1,
        "scope": "reference-material-governance-only",
        "pipeline_or_delivery_mutation": False,
        "summary": {
            "candidate_files": len(intake_items),
            "exact_duplicates": sum(
                item["status"] == "EXACT_DUPLICATE" for item in intake_items
            ),
            "unique_pending_review": sum(
                item["status"] == "UNIQUE_PENDING_REVIEW" for item in intake_items
            ),
            "reviewed_promotions": len(promotion_items),
            "promoted_exact": sum(
                item["status"] == "PROMOTED_EXACT" for item in promotion_items
            ),
        },
        "promotions": promotion_items,
        "intake": intake_items,
    }
