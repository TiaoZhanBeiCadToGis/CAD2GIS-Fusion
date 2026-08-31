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
from .input_package import (
    DesignInputError,
    DesignInputManifest,
    DesignInputPackage,
    EvidenceIndex,
    FrozenInputFile,
    InputRelation,
    InputValidationIssue,
    load_design_input,
)
from .constraints import evaluate_structural_constraints
from .scoring import score_scenario
from .qgis_adapter import (
    QGIS_INTERFACE_ACTIONS,
    DesignQgisAdapter,
    QgisReviewAction,
    QgisReviewRequest,
)

__all__ = [
    "MODEL_SCHEMA_VERSION",
    "CandidateKind",
    "CandidateObject",
    "CandidateRelation",
    "ConstraintResult",
    "ConstraintStatus",
    "ConversionFeedback",
    "DesignQgisAdapter",
    "DesignInputError",
    "DesignInputManifest",
    "DesignInputPackage",
    "DesignMode",
    "DesignStatus",
    "EvidenceIndex",
    "FrozenInputFile",
    "InputRelation",
    "InputValidationIssue",
    "PublicationRecord",
    "QGIS_INTERFACE_ACTIONS",
    "QgisReviewAction",
    "QgisReviewRequest",
    "ReviewDecision",
    "Scenario",
    "ScoreBreakdown",
    "SpatialStatus",
    "load_design_input",
    "evaluate_structural_constraints",
    "score_scenario",
]
