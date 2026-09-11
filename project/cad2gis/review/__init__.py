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
from .adapter import (
    ReviewAdapterError,
    load_conversion_dataset,
    load_design_version_dataset,
)

__all__ = [
    "ReviewCatalogError",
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
    "RuleCatalog",
    "RuleSpec",
    "load_rule_catalog",
    "load_conversion_dataset",
    "load_design_version_dataset",
]
