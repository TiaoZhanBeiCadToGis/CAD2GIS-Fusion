"""Deterministic SQLite FTS5 index builder."""

from __future__ import annotations

from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import tempfile

from .models import KnowledgeCatalog, KnowledgeIndexManifest
from .tokenizer import searchable_text


def _logical_digest(catalog: KnowledgeCatalog) -> str:
    record = {
        "schema_version": catalog.schema_version,
        "catalog_digest": catalog.digest,
        "sources": sorted({item.sha256 for item in catalog.documents}),
        "chunks": [item.text_sha256 for item in sorted(catalog.chunks, key=lambda item: item.chunk_id)],
    }
    encoded = json.dumps(record, sort_keys=True, separators=(",", ":")).encode()
    return sha256(encoded).hexdigest()


def _tags(values: tuple[str, ...]) -> str:
    return "|" + "|".join(values) + "|"


def build_index(catalog: KnowledgeCatalog, output: str | Path) -> KnowledgeIndexManifest:
    target = Path(output).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp", dir=target.parent)
    os.close(descriptor)
    temporary = Path(temporary_name)
    digest = _logical_digest(catalog)
    try:
        connection = sqlite3.connect(temporary)
        try:
            connection.executescript("""
                PRAGMA journal_mode=DELETE;
                PRAGMA synchronous=FULL;
                CREATE TABLE manifest (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE chunks (
                    chunk_id TEXT PRIMARY KEY,
                    profiles TEXT NOT NULL,
                    object_types TEXT NOT NULL,
                    rule_ids TEXT NOT NULL,
                    record_json TEXT NOT NULL
                );
                CREATE VIRTUAL TABLE chunks_fts USING fts5(
                    chunk_id UNINDEXED, section, text, tokenize='unicode61'
                );
            """)
            manifest = {
                "schema_version": catalog.schema_version,
                "catalog_digest": catalog.digest,
                "source_digests": sorted({item.sha256 for item in catalog.documents}),
                "chunk_count": len(catalog.chunks),
                "digest": digest,
            }
            connection.executemany(
                "INSERT INTO manifest(key, value) VALUES (?, ?)",
                sorted((key, json.dumps(value, ensure_ascii=False, sort_keys=True)) for key, value in manifest.items()),
            )
            for chunk in sorted(catalog.chunks, key=lambda item: item.chunk_id):
                record_json = json.dumps(chunk.to_record(), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                connection.execute(
                    "INSERT INTO chunks VALUES (?, ?, ?, ?, ?)",
                    (chunk.chunk_id, _tags(chunk.profiles), _tags(chunk.object_types), _tags(chunk.rule_ids), record_json),
                )
                connection.execute(
                    "INSERT INTO chunks_fts(chunk_id, section, text) VALUES (?, ?, ?)",
                    (chunk.chunk_id, searchable_text(chunk.section), searchable_text(chunk.text)),
                )
            connection.commit()
        finally:
            connection.close()
        os.replace(temporary, target)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    return KnowledgeIndexManifest(
        path=target,
        schema_version=catalog.schema_version,
        catalog_digest=catalog.digest,
        source_digests=tuple(sorted({item.sha256 for item in catalog.documents})),
        chunk_count=len(catalog.chunks),
        digest=digest,
    )


__all__ = ["build_index"]
