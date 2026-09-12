"""Strict YAML catalog loading for standards evidence."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path
from typing import Any, Mapping

import yaml

from .models import KnowledgeCatalog, StandardChunk, StandardDocument


_CATALOG_KEYS = {"schema_version", "documents", "chunks"}
_DOCUMENT_KEYS = {
    "document_id", "title", "version", "source_path", "sha256", "profiles",
    "review_status", "object_types", "rule_ids",
}
_CHUNK_KEYS = {
    "chunk_id", "document_id", "section", "page_start", "page_end", "text",
    "extraction_status", "profiles", "object_types", "rule_ids", "authority",
}


def _mapping(value: Any, context: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{context} must be an object")
    return value


def _exact_keys(value: Mapping[str, Any], allowed: set[str], context: str) -> None:
    unknown = set(value) - allowed
    if unknown:
        raise ValueError(f"{context} contains unknown keys: {sorted(unknown)}")


def _source_path(raw: Any, root: Path) -> Path:
    relative = Path(str(raw))
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError("source path escape is not allowed")
    resolved = (root / relative).resolve()
    if not resolved.is_relative_to(root.resolve()):
        raise ValueError("source path escape is not allowed")
    if not resolved.is_file():
        raise ValueError(f"source file is missing: {relative.as_posix()}")
    return resolved


def load_knowledge_catalog(
    path: str | Path,
    *,
    source_root: str | Path | None = None,
) -> KnowledgeCatalog:
    catalog_path = Path(path).resolve()
    root = Path(source_root).resolve() if source_root is not None else catalog_path.parent
    payload = _mapping(yaml.safe_load(catalog_path.read_text(encoding="utf-8")), "catalog")
    _exact_keys(payload, _CATALOG_KEYS, "catalog")
    if not isinstance(payload.get("documents"), list) or not isinstance(payload.get("chunks", []), list):
        raise ValueError("catalog documents and chunks must be lists")

    documents: list[StandardDocument] = []
    for index, raw in enumerate(payload["documents"]):
        record = _mapping(raw, f"document[{index}]")
        _exact_keys(record, _DOCUMENT_KEYS, f"document[{index}]")
        source = _source_path(record.get("source_path"), root)
        actual = sha256(source.read_bytes()).hexdigest()
        expected = str(record.get("sha256", "")).lower()
        if actual != expected:
            raise ValueError(f"document hash mismatch: {record.get('document_id')}")
        documents.append(StandardDocument(
            document_id=record.get("document_id", ""),
            title=record.get("title", ""),
            version=record.get("version", ""),
            source_path=source,
            sha256=expected,
            profiles=tuple(record.get("profiles") or ()),
            review_status=record.get("review_status", ""),
            object_types=tuple(record.get("object_types") or ()),
            rule_ids=tuple(record.get("rule_ids") or ()),
        ))
    by_id = {item.document_id: item for item in documents}

    chunks: list[StandardChunk] = []
    for index, raw in enumerate(payload.get("chunks", [])):
        record = _mapping(raw, f"chunk[{index}]")
        _exact_keys(record, _CHUNK_KEYS, f"chunk[{index}]")
        document = by_id.get(str(record.get("document_id", "")))
        if document is None:
            raise ValueError("chunk references an unknown document")
        chunks.append(StandardChunk.create(
            chunk_id=record.get("chunk_id", ""),
            document=document,
            section=record.get("section", ""),
            page_start=record.get("page_start", 0),
            page_end=record.get("page_end", 0),
            text=str(record.get("text", "")),
            extraction_status=record.get("extraction_status", ""),
            profiles=tuple(record.get("profiles") or document.profiles),
            object_types=tuple(record.get("object_types") or ()),
            rule_ids=tuple(record.get("rule_ids") or ()),
            authority=record.get("authority", "REFERENCE"),
        ))
    return KnowledgeCatalog(str(payload.get("schema_version", "")), tuple(documents), tuple(chunks))


__all__ = ["load_knowledge_catalog"]
