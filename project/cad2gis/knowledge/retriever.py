"""Metadata-first, bounded full-text retrieval."""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3
from typing import Sequence

from .models import StandardChunk
from .tokenizer import compile_fts_query


def _scope_clause(column: str, values: Sequence[str]) -> tuple[str, list[str]]:
    clean = sorted({str(value).strip() for value in values if str(value).strip()})
    if not clean:
        return "", []
    clauses = [f"c.{column} LIKE ?" for _ in clean]
    return f" AND (c.{column} LIKE '%|*|%' OR {' OR '.join(clauses)})", [f"%|{value}|%" for value in clean]


def retrieve(
    index: str | Path,
    query: str,
    *,
    profile: str,
    object_types: Sequence[str],
    rule_ids: Sequence[str],
    limit: int = 6,
) -> tuple[StandardChunk, ...]:
    path = Path(index).resolve()
    if not path.is_file():
        raise ValueError("knowledge index is missing")
    fts_query = compile_fts_query(query)
    if not fts_query:
        return ()
    bounded_limit = min(max(int(limit), 1), 6)
    sql = (
        "SELECT c.record_json FROM chunks AS c "
        "JOIN chunks_fts ON chunks_fts.chunk_id = c.chunk_id "
        "WHERE chunks_fts MATCH ? "
        "AND (c.profiles LIKE ? OR c.profiles LIKE '%|*|%')"
    )
    parameters: list[object] = [fts_query, f"%|{profile}|%"]
    for column, values in (("object_types", object_types), ("rule_ids", rule_ids)):
        clause, clause_parameters = _scope_clause(column, values)
        sql += clause
        parameters.extend(clause_parameters)
    sql += " ORDER BY bm25(chunks_fts), c.chunk_id LIMIT ?"
    parameters.append(bounded_limit)
    with sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True) as connection:
        rows = connection.execute(sql, parameters).fetchall()
    return tuple(StandardChunk.from_record(json.loads(row[0])) for row in rows)


__all__ = ["retrieve"]
