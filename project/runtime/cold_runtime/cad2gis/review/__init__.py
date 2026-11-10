"""Evidence-first deterministic review for converted telecom GIS deliverables."""

from .catalog import ReviewCatalogError, RuleCatalog, RuleSpec, load_rule_catalog
from .models import (
    ReviewDataset,
    ReviewFinding,
    ReviewRun,
    ReviewSeverity,
    ReviewStatus,
    RuleEvaluation,
)
from .engine import ReviewEngine
from .decisions import ReviewDecision
from .workspace import ReviewWorkspace, ReviewWorkspaceError
from .ground_truth import GroundTruthError, evaluate_ground_truth
from .insights import SoftInsight, SoftInsightError, SoftInsightRun, generate_soft_insights
from .pushpk import PushPkAdapterError, load_pushpk_dataset
from .adapter import (
    ReviewAdapterError,
    load_conversion_dataset,
    load_design_version_dataset,
)

__all__ = [
    "ReviewCatalogError",
    "GroundTruthError",
    "PushPkAdapterError",
    "ReviewAdapterError",
    "ReviewFinding",
    "ReviewDataset",
    "ReviewEngine",
    "ReviewDecision",
    "ReviewRun",
    "ReviewSeverity",
    "ReviewStatus",
    "RuleEvaluation",
    "ReviewWorkspace",
    "ReviewWorkspaceError",
    "SoftInsight",
    "SoftInsightError",
    "SoftInsightRun",
    "RuleCatalog",
    "RuleSpec",
    "load_rule_catalog",
    "load_conversion_dataset",
    "load_design_version_dataset",
    "load_pushpk_dataset",
    "evaluate_ground_truth",
    "generate_soft_insights",
]
