"""Explicit review queue; this is not active learning and never alters auto metrics."""

from __future__ import annotations

from cad2gis.contracts import ConfidenceLevel, SemanticCandidate


def build_review_queue(candidates: list[SemanticCandidate]) -> list[SemanticCandidate]:
    return [
        candidate
        for candidate in candidates
        if candidate.review_required or candidate.confidence in {ConfidenceLevel.LOW, ConfidenceLevel.UNRESOLVED}
    ]
