from __future__ import annotations

import hashlib
import sqlite3
from dataclasses import replace
from pathlib import Path
from types import MappingProxyType

from cad2gis.design.unified_pipeline import UnifiedAssistedDesignResult


def create_bound_public_source(
    result: UnifiedAssistedDesignResult,
    path: Path,
    *,
    bpe_code: str | None = None,
) -> tuple[UnifiedAssistedDesignResult, Path]:
    """Create a minimal masked public source and bind it to a design result."""

    with sqlite3.connect(path) as connection:
        connection.execute(
            'CREATE TABLE "IMB" ("CODE" TEXT PRIMARY KEY, "BPE_CODE" TEXT)'
        )
        connection.execute(
            'INSERT INTO "IMB" ("CODE", "BPE_CODE") VALUES (?, ?)',
            ("IMB-FIXTURE", bpe_code),
        )
        connection.execute("CREATE TABLE survey_marker (code TEXT PRIMARY KEY)")
        connection.execute("INSERT INTO survey_marker VALUES ('READ_ONLY_SOURCE')")
    return bind_public_source(result, path), path


def bind_public_source(
    result: UnifiedAssistedDesignResult, path: Path
) -> UnifiedAssistedDesignResult:
    fingerprint = hashlib.sha256(path.read_bytes()).hexdigest().upper()
    scenario = replace(
        result.request.scenario,
        source_fingerprints=MappingProxyType(
            {
                **dict(result.request.scenario.source_fingerprints),
                "PUBLIC_SURVEY_GPKG": fingerprint,
            }
        ),
    )
    request = replace(result.request, scenario=scenario)
    return replace(result, request=request)
