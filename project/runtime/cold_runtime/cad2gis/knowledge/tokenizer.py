"""Deterministic search tokens for mixed Chinese and Latin standards text."""

from __future__ import annotations

import re


_TOKEN_RUN = re.compile(r"[\u3400-\u9fff]+|[A-Za-z0-9]+(?:[-_.][A-Za-z0-9]+)*")
_CJK_RUN = re.compile(r"^[\u3400-\u9fff]+$")

# Deliberately small, reviewable vocabulary for the German source standard. It
# expands search only; returned evidence always remains the verbatim source text.
_AUDITED_EQUIVALENTS: dict[str, tuple[str, ...]] = {
    "光缆": ("glasfaser", "glasfaserkabel", "gf-kabel", "kabel"),
    "线缆": ("glasfaserkabel", "gf-kabel", "kabel"),
    "接入": ("anschluss", "hausanschluss", "anbindung"),
    "入户": ("hausanschluss", "gebaeudeanschluss", "gebäudeanschluss"),
    "住户": ("wohneinheit", "wohneinheiten", "hausanschluss"),
    "主干": ("hauptkabel", "haupttrasse", "backbone"),
    "线路": ("leitung", "kabel", "trasse"),
    "管道": ("rohr", "rohrverband", "kabelkanal"),
}


def search_tokens(text: str, *, unique: bool = False) -> tuple[str, ...]:
    """Return stable CJK bigrams and normalized Latin tokens.

    SQLite's built-in unicode tokenizer treats an uninterrupted Chinese phrase as
    one token. Overlapping bigrams preserve useful phrase matching without adding
    an opaque embedding dependency to the auditable standards index.
    """

    tokens: list[str] = []
    for run in _TOKEN_RUN.findall(text):
        if _CJK_RUN.fullmatch(run):
            tokens.extend(run if len(run) == 1 else (run[index : index + 2] for index in range(len(run) - 1)))
        else:
            tokens.append(run.lower())
    if not unique:
        return tuple(tokens)
    return tuple(dict.fromkeys(tokens))


def searchable_text(text: str) -> str:
    """Render tokens as whitespace-separated text for SQLite FTS5."""

    return " ".join(search_tokens(text))


def compile_fts_query(text: str) -> str:
    """Compile text into ANDed concepts with audited bilingual alternatives."""

    concepts: list[str] = []
    for token in search_tokens(text, unique=True):
        alternatives = (token, *_AUDITED_EQUIVALENTS.get(token, ()))
        quoted = [f'"{item.replace(chr(34), chr(34) * 2)}"' for item in dict.fromkeys(alternatives)]
        concepts.append("(" + " OR ".join(quoted) + ")")
    return " AND ".join(concepts)


__all__ = ["compile_fts_query", "search_tokens", "searchable_text"]
