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
from .review import ReviewError, ReviewService
from .writers import CandidatePackage, load_candidate_package, write_candidate_package
from .validation import validate_design_delivery
from .gaps import (
    EngineeringGap,
    GapDecision,
    GapDecisionStatus,
    GapInventory,
    GapKind,
    GapSeverity,
    load_gap_inventory,
    stable_gap_id,
    write_gap_inventory,
)
from .gap_analysis import GapAnalysisError, analyze_engineering_gaps, load_design_profile
from .workspace import DesignWorkspace, DesignWorkspaceError
from .network_graph import EvidenceNetworkGraph, NetworkGraphError, SupportedRoute
from .drop_routing import DROP_GENERATION_RULE, DropRoutingError, generate_drop_scenario
from .optimization import (
    OPTIMIZATION_GENERATION_RULE,
    OptimizationError,
    generate_optimization_scenario,
)
from .session import PersistentReviewSession, SESSION_SCHEMA_VERSION
from .versioning import (
    DESIGN_VERSION_SCHEMA_VERSION,
    DesignVersion,
    DesignVersionError,
    create_design_version,
    load_design_version,
)
from .metrics import summarize_design_metrics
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
    "CandidatePackage",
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
    "DesignVersion",
    "DesignVersionError",
    "DesignWorkspace",
    "DesignWorkspaceError",
    "DESIGN_VERSION_SCHEMA_VERSION",
    "DROP_GENERATION_RULE",
    "DropRoutingError",
    "EvidenceIndex",
    "EngineeringGap",
    "EvidenceNetworkGraph",
    "FrozenInputFile",
    "GapDecision",
    "GapDecisionStatus",
    "GapAnalysisError",
    "GapInventory",
    "GapKind",
    "GapSeverity",
    "InputRelation",
    "InputValidationIssue",
    "NetworkGraphError",
    "OPTIMIZATION_GENERATION_RULE",
    "OptimizationError",
    "PersistentReviewSession",
    "PublicationRecord",
    "QGIS_INTERFACE_ACTIONS",
    "QgisReviewAction",
    "QgisReviewRequest",
    "ReviewDecision",
    "ReviewError",
    "ReviewService",
    "Scenario",
    "SESSION_SCHEMA_VERSION",
    "ScoreBreakdown",
    "SpatialStatus",
    "SupportedRoute",
    "load_design_input",
    "load_design_profile",
    "load_gap_inventory",
    "evaluate_structural_constraints",
    "score_scenario",
    "load_candidate_package",
    "write_candidate_package",
    "validate_design_delivery",
    "summarize_design_metrics",
    "analyze_engineering_gaps",
    "create_design_version",
    "generate_drop_scenario",
    "generate_optimization_scenario",
    "load_design_version",
    "stable_gap_id",
    "write_gap_inventory",
]
