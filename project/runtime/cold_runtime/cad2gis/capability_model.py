"""Immutable contracts for evidence-detected conversion capabilities."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping


class CapabilityStatus(str, Enum):
    AVAILABLE = "AVAILABLE"
    PARTIAL = "PARTIAL"
    CONFLICTING = "CONFLICTING"
    ABSENT = "ABSENT"


class CapabilityPhase(str, Enum):
    SOURCE = "SOURCE"
    DELIVERY = "DELIVERY"


class CapabilityName(str, Enum):
    TERMINAL_BUILDING_SERVICE = "terminal_building_service"
    HOMEPASS_AREA_SERVICE = "homepass_area_service"
    ROOTED_OPTICAL_NETWORK = "rooted_optical_network"
    SUPPORT_COLOCATION = "support_colocation"
    CARRIER_NETWORK = "carrier_network"
    LEGEND_CODEBOOK = "legend_codebook"
    PROJECT_PARTICIPANTS = "project_participants"
    SERVICE_ZONE_HIERARCHY = "service_zone_hierarchy"
    ADDRESS_CONTEXT = "address_context"
    SCHEMATIC_FIBRE_ALLOCATION = "schematic_fibre_allocation"
    MULTIDIMENSIONAL_CLASSIFICATION = "multidimensional_classification"


def _freeze(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType({str(key): _freeze(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(item) for item in value)
    if isinstance(value, tuple):
        return tuple(_freeze(item) for item in value)
    if isinstance(value, set):
        return frozenset(_freeze(item) for item in value)
    return value


def _plain(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (tuple, list, frozenset, set)):
        return [_plain(item) for item in value]
    if isinstance(value, Enum):
        return value.value
    return value


@dataclass(frozen=True)
class CapabilityFinding:
    name: CapabilityName
    phase: CapabilityPhase
    status: CapabilityStatus
    reason_codes: tuple[str, ...] = ()
    evidence_refs: tuple[str, ...] = ()
    settings: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "reason_codes", tuple(dict.fromkeys(self.reason_codes)))
        object.__setattr__(self, "evidence_refs", tuple(dict.fromkeys(self.evidence_refs)))
        object.__setattr__(self, "settings", _freeze(dict(self.settings)))

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name.value,
            "phase": self.phase.value,
            "status": self.status.value,
            "reason_codes": list(self.reason_codes),
            "evidence_refs": list(self.evidence_refs),
            "settings": _plain(self.settings),
        }


@dataclass(frozen=True)
class CapabilityReport:
    findings: tuple[CapabilityFinding, ...]

    def __post_init__(self) -> None:
        names = [item.name for item in self.findings]
        if len(names) != len(set(names)):
            raise ValueError("A capability report cannot contain duplicate names")

    def require(self, name: CapabilityName) -> CapabilityFinding:
        matches = tuple(item for item in self.findings if item.name is name)
        if len(matches) != 1:
            raise ValueError(f"Expected one finding for {name.value}, got {len(matches)}")
        return matches[0]

    def merged_with(self, other: "CapabilityReport") -> "CapabilityReport":
        return merge_capability_reports(self, other)

    def to_dict(self) -> dict[str, Any]:
        return {
            item.name.value: item.to_dict()
            for item in sorted(self.findings, key=lambda finding: finding.name.value)
        }


def merge_capability_reports(
    first: CapabilityReport,
    second: CapabilityReport,
) -> CapabilityReport:
    """Merge source and delivery observations without losing evidence."""

    by_name = {item.name: item for item in first.findings}
    for later in second.findings:
        earlier = by_name.get(later.name)
        if earlier is None:
            by_name[later.name] = later
            continue
        if earlier.phase is later.phase:
            raise ValueError(
                f"Duplicate {later.name.value} findings in {later.phase.value} phase"
            )
        if earlier.phase is CapabilityPhase.DELIVERY:
            earlier, later = later, earlier

        reasons = tuple(dict.fromkeys((*earlier.reason_codes, *later.reason_codes)))
        evidence = tuple(dict.fromkeys((*earlier.evidence_refs, *later.evidence_refs)))
        settings = dict(earlier.settings)
        setting_conflicts = [
            key for key, value in later.settings.items()
            if key in settings and settings[key] != value
        ]
        settings.update(dict(later.settings))
        status = later.status
        if CapabilityStatus.CONFLICTING in {earlier.status, later.status} or setting_conflicts:
            status = CapabilityStatus.CONFLICTING
            reasons = tuple(dict.fromkeys((*reasons, "PHASE_SETTING_CONFLICT")))
        else:
            # Reports accumulate evidence across phases. A later observation
            # that sees only part of an already-complete source contract does
            # not erase that capability; only a real conflict can downgrade it.
            rank = {
                CapabilityStatus.ABSENT: 0,
                CapabilityStatus.PARTIAL: 1,
                CapabilityStatus.AVAILABLE: 2,
            }
            status = max(
                (earlier.status, later.status), key=lambda item: rank[item]
            )
        by_name[later.name] = CapabilityFinding(
            name=later.name,
            phase=CapabilityPhase.DELIVERY,
            status=status,
            reason_codes=reasons,
            evidence_refs=evidence,
            settings=settings,
        )
    return CapabilityReport(tuple(sorted(by_name.values(), key=lambda item: item.name.value)))
