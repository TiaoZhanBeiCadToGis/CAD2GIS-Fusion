"""Public assisted-design domain API.

Downstream modules should import stable contracts from :mod:`cad2gis.design`
rather than depending on the internal layout of the design package.
"""

from .models import (
    MODEL_SCHEMA_VERSION,
    CandidateKind,
    CandidateObject,
    CandidateRelation,
    ConstraintResult,
    ConstraintStatus,
    ConversionFeedback,
    DesignMode,
    DesignStatus,
    PublicationRecord,
    ReviewDecision,
    Scenario,
    ScoreBreakdown,
    SpatialStatus,
)

__all__ = [
    "MODEL_SCHEMA_VERSION",
    "CandidateKind",
    "CandidateObject",
    "CandidateRelation",
    "ConstraintResult",
    "ConstraintStatus",
    "ConversionFeedback",
    "DesignMode",
    "DesignStatus",
    "PublicationRecord",
    "ReviewDecision",
    "Scenario",
    "ScoreBreakdown",
    "SpatialStatus",
]
