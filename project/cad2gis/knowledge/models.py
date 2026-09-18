"""Immutable, traceable records for the local standards knowledge index."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import re
from typing import Any, Iterable, Mapping


_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_EXTRACTION_STATES = {"EXTRACTED", "NO_TEXT"}
_AUTHORITIES = {"REFERENCE", "HARD_RULE"}


def _strings(values: Iterable[str], name: str, *, allow_empty: bool = False) -> tuple[str, ...]:
    result = tuple(str(value).strip() for value in values)
    if any(not value for value in result):
        raise ValueError(f"{name} contains an empty value")
    if not allow_empty and not result:
        raise ValueError(f"{name} must not be empty")
    if len(set(result)) != len(result):
        raise ValueError(f"{name} contains duplicates")
    return result


def _required_text(value: str, name: str) -> str:
    text = str(value).strip()
    if not text:
        raise ValueError(f"{name} is required")
    return text


def _canonical_digest(value: Mapping[str, Any]) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class StandardDocument:
    document_id: str
    title: str
    version: str
    source_path: Path
    sha256: str
    profiles: tuple[str, ...]
    review_status: str
    object_types: tuple[str, ...] = ()
    rule_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "document_id", _required_text(self.document_id, "document_id"))
        object.__setattr__(self, "title", _required_text(self.title, "title"))
        object.__setattr__(self, "version", _required_text(self.version, "version"))
        object.__setattr__(self, "source_path", Path(self.source_path).resolve())
        digest = str(self.sha256).lower()
        if not _SHA256.fullmatch(digest):
            raise ValueError("document sha256 must contain 64 hexadecimal characters")
        object.__setattr__(self, "sha256", digest)
        object.__setattr__(self, "profiles", _strings(self.profiles, "profiles"))
        object.__setattr__(self, "review_status", _required_text(self.review_status, "review_status"))
        object.__setattr__(self, "object_types", _strings(self.object_types, "object_types", allow_empty=True))
        object.__setattr__(self, "rule_ids", _strings(self.rule_ids, "rule_ids", allow_empty=True))

    def to_record(self) -> dict[str, Any]:
        return {
            "document_id": self.document_id,
            "title": self.title,
            "version": self.version,
            "source_path": self.source_path.name,
            "sha256": self.sha256,
            "profiles": list(self.profiles),
            "review_status": self.review_status,
            "object_types": list(self.object_types),
            "rule_ids": list(self.rule_ids),
        }


@dataclass(frozen=True, slots=True)
class StandardChunk:
    chunk_id: str
    document_id: str
    document_title: str
    document_version: str
    section: str
    page_start: int
    page_end: int
    text: str
    text_sha256: str
    source_sha256: str
    extraction_status: str
    profiles: tuple[str, ...]
    object_types: tuple[str, ...]
    rule_ids: tuple[str, ...]
    review_status: str
    authority: str = "REFERENCE"

    def __post_init__(self) -> None:
        for name in ("chunk_id", "document_id", "document_title", "document_version", "section", "review_status"):
            object.__setattr__(self, name, _required_text(getattr(self, name), name))
        if isinstance(self.page_start, bool) or self.page_start < 1:
            raise ValueError("page_start must be at least 1")
        if isinstance(self.page_end, bool) or self.page_end < self.page_start:
            raise ValueError("page_end must not precede page_start")
        expected_text_hash = sha256(self.text.encode("utf-8")).hexdigest()
        if self.text_sha256.lower() != expected_text_hash:
            raise ValueError("chunk text hash mismatch")
        object.__setattr__(self, "text_sha256", expected_text_hash)
        source_digest = self.source_sha256.lower()
        if not _SHA256.fullmatch(source_digest):
            raise ValueError("chunk source_sha256 is invalid")
        object.__setattr__(self, "source_sha256", source_digest)
        if self.extraction_status not in _EXTRACTION_STATES:
            raise ValueError("unknown extraction_status")
        if self.extraction_status == "NO_TEXT" and self.text:
            raise ValueError("NO_TEXT chunks cannot contain text")
        if self.authority not in _AUTHORITIES:
            raise ValueError("unknown chunk authority")
        object.__setattr__(self, "profiles", _strings(self.profiles, "profiles"))
        object.__setattr__(self, "object_types", _strings(self.object_types, "object_types", allow_empty=True))
        object.__setattr__(self, "rule_ids", _strings(self.rule_ids, "rule_ids", allow_empty=True))

    @classmethod
    def create(
        cls,
        *,
        chunk_id: str,
        document: StandardDocument,
        section: str,
        page_start: int,
        page_end: int,
        text: str,
        extraction_status: str,
        profiles: Iterable[str] | None = None,
        object_types: Iterable[str] | None = None,
        rule_ids: Iterable[str] | None = None,
        authority: str = "REFERENCE",
    ) -> "StandardChunk":
        return cls(
            chunk_id=chunk_id,
            document_id=document.document_id,
            document_title=document.title,
            document_version=document.version,
            section=section,
            page_start=page_start,
            page_end=page_end,
            text=text,
            text_sha256=sha256(text.encode("utf-8")).hexdigest(),
            source_sha256=document.sha256,
            extraction_status=extraction_status,
            profiles=tuple(profiles if profiles is not None else document.profiles),
            object_types=tuple(object_types if object_types is not None else document.object_types),
            rule_ids=tuple(rule_ids if rule_ids is not None else document.rule_ids),
            review_status=document.review_status,
            authority=authority,
        )

    def to_record(self) -> dict[str, Any]:
        return {
            "chunk_id": self.chunk_id,
            "document_id": self.document_id,
            "document_title": self.document_title,
            "document_version": self.document_version,
            "section": self.section,
            "page_start": self.page_start,
            "page_end": self.page_end,
            "text": self.text,
            "text_sha256": self.text_sha256,
            "source_sha256": self.source_sha256,
            "extraction_status": self.extraction_status,
            "profiles": list(self.profiles),
            "object_types": list(self.object_types),
            "rule_ids": list(self.rule_ids),
            "review_status": self.review_status,
            "authority": self.authority,
        }

    @classmethod
    def from_record(cls, record: Mapping[str, Any]) -> "StandardChunk":
        values = dict(record)
        for name in ("profiles", "object_types", "rule_ids"):
            values[name] = tuple(values.get(name, ()))
        return cls(**values)


@dataclass(frozen=True, slots=True)
class KnowledgeCatalog:
    schema_version: str
    documents: tuple[StandardDocument, ...]
    chunks: tuple[StandardChunk, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "schema_version", _required_text(self.schema_version, "schema_version"))
        document_ids = [item.document_id for item in self.documents]
        chunk_ids = [item.chunk_id for item in self.chunks]
        if len(set(document_ids)) != len(document_ids):
            raise ValueError("duplicate document IDs")
        if len(set(chunk_ids)) != len(chunk_ids):
            raise ValueError("duplicate chunk IDs")
        known = {item.document_id: item for item in self.documents}
        for chunk in self.chunks:
            document = known.get(chunk.document_id)
            if document is None:
                raise ValueError("chunk references an unknown document")
            if chunk.source_sha256 != document.sha256:
                raise ValueError("chunk source hash does not match its document")
            if chunk.authority == "HARD_RULE" and not document.review_status.startswith("REVIEWED"):
                raise ValueError("hard-rule authority requires a reviewed document")

    @property
    def digest(self) -> str:
        return _canonical_digest({
            "schema_version": self.schema_version,
            "documents": [item.to_record() for item in sorted(self.documents, key=lambda item: item.document_id)],
            "chunks": [item.to_record() for item in sorted(self.chunks, key=lambda item: item.chunk_id)],
        })


@dataclass(frozen=True, slots=True)
class KnowledgeIndexManifest:
    path: Path
    schema_version: str
    catalog_digest: str
    source_digests: tuple[str, ...]
    chunk_count: int
    digest: str

    def to_record(self) -> dict[str, Any]:
        return {
            "path": self.path.name,
            "schema_version": self.schema_version,
            "catalog_digest": self.catalog_digest,
            "source_digests": list(self.source_digests),
            "chunk_count": self.chunk_count,
            "digest": self.digest,
        }


__all__ = ["KnowledgeCatalog", "KnowledgeIndexManifest", "StandardChunk", "StandardDocument"]
