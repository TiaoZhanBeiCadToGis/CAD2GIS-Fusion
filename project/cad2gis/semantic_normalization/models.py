"""Immutable sidecar evidence. No references to mutable CAD primitives are retained."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import hashlib
import json
import math
from types import MappingProxyType
from typing import Any, Mapping, Sequence


class DecisionStatus(str, Enum):
    ACCEPTED = 'accepted'
    REVIEW_REQUIRED = 'review_required'
    REJECTED = 'rejected'


def stable_record_id(source_fingerprint: str, source_layout: str,
                     source_handle: str, source_field: str, raw_value: str) -> str:
    """Hash exact source identity, including layout/field and unnormalized text."""
    values = dict(source_fingerprint=source_fingerprint, source_layout=source_layout,
                  source_handle=source_handle, source_field=source_field, raw_value=raw_value)
    if not all(isinstance(value, str) for value in values.values()):
        raise ValueError('Evidence identity components must be strings')
    payload = json.dumps(values, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()


def _freeze(value: Any) -> Any:
    """Copy JSON-compatible values into recursively read-only containers."""
    if isinstance(value, Mapping):
        if not all(isinstance(key, str) for key in value):
            raise ValueError('Attribute keys must be strings')
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(item) for item in value)
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float) and math.isfinite(value):
        return value
    raise ValueError('Attributes must contain finite JSON values')


def _thaw(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {key: _thaw(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_thaw(item) for item in value]
    return value


def _strings(values: Sequence[str]) -> tuple[str, ...]:
    if isinstance(values, str) or not all(isinstance(item, str) for item in values):
        raise ValueError('Expected a sequence of strings')
    return tuple(values)


def _scalar_strings(instance, names):
    for name in names:
        if not isinstance(getattr(instance, name), str):
            raise ValueError(f'{name} must be a string')


class _Immutable:
    def __deepcopy__(self, memo):
        # All descendants are frozen and defensively copied at construction.
        return self


@dataclass(frozen=True)
class SourceTerm(_Immutable):
    source_fingerprint: str
    source_handle: str
    source_layout: str
    source_field: str
    raw_value: str
    geometry_type: str

    def __post_init__(self):
        _scalar_strings(self, self.__dataclass_fields__)


@dataclass(frozen=True)
class NormalizationCandidate(_Immutable):
    concept: str
    attributes: Mapping[str, Any]
    method: str
    rule_id: str
    scope: str
    confidence: float
    evidence_classes: tuple[str, ...]
    evidence_refs: tuple[str, ...]

    def __post_init__(self):
        _scalar_strings(self, ('concept', 'method', 'rule_id', 'scope'))
        if not isinstance(self.attributes, Mapping):
            raise ValueError('Candidate attributes must be a mapping')
        if isinstance(self.confidence, bool) or not isinstance(self.confidence, (int, float)) or not 0 <= self.confidence <= 1:
            raise ValueError('Confidence must be finite and between 0 and 1')
        object.__setattr__(self, 'attributes', _freeze(self.attributes))
        object.__setattr__(self, 'evidence_classes', _strings(self.evidence_classes))
        object.__setattr__(self, 'evidence_refs', _strings(self.evidence_refs))

    def to_dict(self) -> dict:
        return {key: _thaw(value) for key, value in self.__dict__.items()}

    @classmethod
    def from_dict(cls, data: Mapping) -> NormalizationCandidate:
        return cls(**data)


@dataclass(frozen=True)
class NormalizationRecord(_Immutable):
    record_id: str
    source_handle: str
    source_layout: str
    source_field: str
    raw_value: str
    normalized_surface: str
    language_hints: tuple[str, ...]
    candidates: tuple[NormalizationCandidate, ...]
    decision: DecisionStatus = DecisionStatus.REVIEW_REQUIRED
    decision_reason: str = ''
    registry_version: str = ''

    def __post_init__(self):
        _scalar_strings(self, ('record_id', 'source_handle', 'source_layout', 'source_field',
                              'raw_value', 'normalized_surface', 'decision_reason', 'registry_version'))
        candidates = tuple(self.candidates)
        if not all(isinstance(item, NormalizationCandidate) for item in candidates):
            raise ValueError('Expected NormalizationCandidate instances')
        object.__setattr__(self, 'language_hints', _strings(self.language_hints))
        object.__setattr__(self, 'candidates', candidates)
        object.__setattr__(self, 'decision', DecisionStatus(self.decision))

    def to_dict(self) -> dict:
        result = dict(self.__dict__)
        result['language_hints'] = list(self.language_hints)
        result['candidates'] = [item.to_dict() for item in self.candidates]
        result['decision'] = self.decision.value
        return result

    @classmethod
    def from_dict(cls, data: Mapping) -> NormalizationRecord:
        values = dict(data)
        values['candidates'] = tuple(NormalizationCandidate.from_dict(item) for item in values['candidates'])
        return cls(**values)


@dataclass(frozen=True)
class ConceptDefinition(_Immutable):
    name: str
    allowed_source_fields: tuple[str, ...]
    allowed_geometry_types: tuple[str, ...]
    target_layer: str | None
    target_code: str | None
    subtype: str | None
    allowed_attributes: tuple[str, ...]

    def __post_init__(self):
        _scalar_strings(self, ('name',))
        for field in ('target_layer', 'target_code', 'subtype'):
            if getattr(self, field) is not None:
                _scalar_strings(self, (field,))
        for field in ('allowed_source_fields', 'allowed_geometry_types', 'allowed_attributes'):
            object.__setattr__(self, field, _strings(getattr(self, field)))


@dataclass(frozen=True)
class SemanticView(_Immutable):
    """A snapshot of accepted records; review/rejected evidence never leaks in.

    Context decisions and schema authorization belong to Task 4. This class
    does not accept candidates or infer new concepts on its own.
    """
    _accepted: Mapping[tuple[str, str], tuple[NormalizationCandidate, ...]]

    def __post_init__(self):
        object.__setattr__(self, '_accepted', MappingProxyType({key: tuple(value) for key, value in self._accepted.items()}))

    @classmethod
    def from_records(cls, records: Sequence[NormalizationRecord]) -> SemanticView:
        accepted: dict[tuple[str, str], list[NormalizationCandidate]] = {}
        for record in records:
            if record.decision is DecisionStatus.ACCEPTED:
                accepted.setdefault((record.source_handle, record.source_layout), []).extend(record.candidates)
        return cls(accepted)

    def accepted_candidates_for(self, handle: str, layout: str = 'Model') -> tuple[NormalizationCandidate, ...]:
        return self._accepted.get((handle, layout), ())

    def has_concept(self, handle: str, concept: str, layout: str = 'Model') -> bool:
        return any(item.concept == concept for item in self.accepted_candidates_for(handle, layout))
