"""Build dependency-ordered conversion plans from capability findings."""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Mapping

from .capability_model import CapabilityName, CapabilityReport, CapabilityStatus


DEPENDENCIES: Mapping[str, tuple[str, ...]] = {
    "legend_codebook": (),
    "project_participants": (),
    "address_context": (),
    "support_colocation": (),
    "rooted_optical_network": ("support_colocation",),
    "carrier_network": ("support_colocation", "rooted_optical_network"),
    "terminal_building_service": ("rooted_optical_network",),
    "homepass_area_service": ("support_colocation", "rooted_optical_network"),
    "service_zone_hierarchy": (
        "rooted_optical_network",
        "terminal_building_service|homepass_area_service",
    ),
    "schematic_fibre_allocation": (),
    "multidimensional_classification": (),
}


def _plain(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (tuple, list, set, frozenset)):
        return [_plain(item) for item in value]
    return value


@dataclass(frozen=True)
class StrategyStep:
    step_id: str
    enabled: bool
    status: str
    reason_codes: tuple[str, ...]
    evidence_refs: tuple[str, ...]
    blocked_by: tuple[str, ...]
    settings: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "settings", MappingProxyType(dict(self.settings)))

    def to_dict(self) -> dict[str, Any]:
        return {
            "step_id": self.step_id,
            "enabled": self.enabled,
            "status": self.status,
            "reason_codes": list(self.reason_codes),
            "evidence_refs": list(self.evidence_refs),
            "blocked_by": list(self.blocked_by),
            "settings": _plain(self.settings),
        }


@dataclass(frozen=True)
class StrategyPlan:
    steps: tuple[StrategyStep, ...]
    service_strategy: str

    @property
    def enabled_steps(self) -> tuple[StrategyStep, ...]:
        return tuple(step for step in self.steps if step.enabled)

    def step(self, step_id: str) -> StrategyStep:
        matches = tuple(step for step in self.steps if step.step_id == step_id)
        if len(matches) != 1:
            raise KeyError(step_id)
        return matches[0]

    def executor_settings(self, step_id: str) -> Mapping[str, Any]:
        step = self.step(step_id)
        if not step.enabled:
            raise KeyError(step_id)
        return step.settings

    def to_dict(self) -> dict[str, Any]:
        return {
            "service_strategy": self.service_strategy,
            "steps": [step.to_dict() for step in self.steps],
            "enabled_steps": [step.step_id for step in self.enabled_steps],
        }


def _topological_order(dependencies: Mapping[str, tuple[str, ...]]) -> tuple[str, ...]:
    names = set(dependencies)
    expanded: dict[str, set[str]] = {}
    for name, requirements in dependencies.items():
        expanded[name] = {
            alternative
            for requirement in requirements
            for alternative in requirement.split("|")
            if alternative in names
        }
    order: list[str] = []
    remaining = dict(expanded)
    while remaining:
        ready = sorted(name for name, needs in remaining.items() if needs <= set(order))
        if not ready:
            cycle = ", ".join(sorted(remaining))
            raise ValueError(f"Capability dependency cycle: {cycle}")
        for name in ready:
            order.append(name)
            remaining.pop(name)
    return tuple(order)


def build_strategy_plan(report: CapabilityReport) -> StrategyPlan:
    """Enable only available findings whose dependencies are satisfied."""

    findings = {item.name.value: item for item in report.findings}
    steps: list[StrategyStep] = []
    enabled: set[str] = set()
    for step_id in _topological_order(DEPENDENCIES):
        finding = findings.get(step_id)
        if finding is None:
            raise ValueError(f"Capability report missing {step_id}")
        blocked_by: list[str] = []
        for requirement in DEPENDENCIES[step_id]:
            alternatives = requirement.split("|")
            if not any(alternative in enabled for alternative in alternatives):
                blocked_by.append(requirement)
        is_available = finding.status is CapabilityStatus.AVAILABLE
        is_enabled = is_available and not blocked_by
        reasons = list(finding.reason_codes)
        if blocked_by:
            reasons.append("DEPENDENCY_BLOCKED")
        step = StrategyStep(
            step_id=step_id,
            enabled=is_enabled,
            status=finding.status.value,
            reason_codes=tuple(dict.fromkeys(reasons)),
            evidence_refs=finding.evidence_refs,
            blocked_by=tuple(blocked_by),
            settings=finding.settings,
        )
        steps.append(step)
        if is_enabled:
            enabled.add(step_id)

    terminal = "terminal_building_service" in enabled
    homepass = "homepass_area_service" in enabled
    if terminal and homepass:
        service_strategy = "hybrid"
    elif terminal:
        service_strategy = "terminal_pbo_building"
    elif homepass:
        service_strategy = "homepass_fat_area"
    else:
        service_strategy = "conservative"
    return StrategyPlan(tuple(steps), service_strategy)
