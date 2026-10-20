"""Versioned, offline, exact-term registry with atomic fail-closed validation.

Only reviewed global rules are returned by match(). Scoped vocabulary needs
an explicit scope resolver in a later task and cannot silently become global.
No runtime publication or LLM calls are performed here.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re
from types import MappingProxyType
from typing import Mapping
import unicodedata

from .models import ConceptDefinition, NormalizationCandidate, _Immutable, _freeze

_SOURCE_FIELDS = {'text', 'text_content', 'layer', 'block_name', 'block_attrs'}
_GEOMETRIES = {'Point', 'MultiPoint', 'LineString', 'MultiLineString', 'Polygon', 'MultiPolygon', 'GeometryCollection', 'Unknown'}
_LAYERS = {'SITE', 'BOITE', 'PTECH', 'IMB', 'CABLE', 'INFRASTRUCTURE', 'ZPM', 'ZNRO'}
_SCOPES = {'global', 'project', 'family', 'drawing'}


def _surface(value: str) -> str:
    # Exact aliases only. Broader punctuation/unit grammars belong to Task 2.
    return ' '.join(unicodedata.normalize('NFKC', value).casefold().split())


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'duplicate JSON key: {key}')
        result[key] = value
    return result


def _text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'{label} must be a nonempty string')
    return value


def _list(value, label, *, nonempty=True):
    if not isinstance(value, list) or (nonempty and not value):
        raise ValueError(f'{label} must be a {"nonempty " if nonempty else ""}list')
    for item in value:
        _text(item, label)
    if len(value) != len(set(value)):
        raise ValueError(f'{label} contains duplicate values')
    return tuple(value)


def _source_field(value):
    return value in _SOURCE_FIELDS or (value.startswith('block_attrs:') and bool(value[len('block_attrs:'):]))


def _field_allowed(value, allowed):
    return value in allowed or (value.startswith('block_attrs:') and 'block_attrs' in allowed)


def _keys(data, required, label):
    if not isinstance(data, dict) or set(data) != set(required):
        raise ValueError(f'{label} requires exactly these fields: {sorted(required)}')


@dataclass(frozen=True)
class NormalizationRegistry(_Immutable):
    schema_version: int
    registry_version: str
    _concepts: Mapping[str, ConceptDefinition]
    _rules: tuple[Mapping, ...]

    @classmethod
    def load(cls, path: Path) -> NormalizationRegistry:
        """Validate the entire document before exposing any rule."""
        with Path(path).open(encoding='utf-8') as stream:
            data = json.load(stream, object_pairs_hook=_unique_object,
                             parse_constant=lambda value: (_ for _ in ()).throw(ValueError(f'Nonfinite JSON value: {value}')))
        _keys(data, ('schema_version', 'registry_version', 'concepts', 'rules'), 'registry')
        if type(data['schema_version']) is not int or data['schema_version'] != 1:
            raise ValueError('Unsupported schema_version (expected 1)')
        version = _text(data['registry_version'], 'registry_version')
        if not re.fullmatch(r'(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)', version):
            raise ValueError('registry_version must be major.minor.patch')
        if not isinstance(data['concepts'], list) or not data['concepts']:
            raise ValueError('concepts must be a nonempty list')
        concepts = {}
        for row in data['concepts']:
            _keys(row, ConceptDefinition.__dataclass_fields__, 'concept')
            name = _text(row['name'], 'concept name')
            if name in concepts:
                raise ValueError(f'duplicate concept: {name}')
            fields = _list(row['allowed_source_fields'], 'allowed_source_fields')
            geometries = _list(row['allowed_geometry_types'], 'allowed_geometry_types')
            attributes = _list(row['allowed_attributes'], 'allowed_attributes', nonempty=False)
            if not all(_source_field(field) for field in fields):
                raise ValueError(f'Invalid source field for concept {name}')
            if not set(geometries) <= _GEOMETRIES:
                raise ValueError(f'Invalid geometry type for concept {name}')
            if row['target_layer'] not in _LAYERS | {None, ''}:
                raise ValueError(f'Invalid target_layer for concept {name}')
            for key in ('target_code', 'subtype'):
                if row[key] is not None and not isinstance(row[key], str):
                    raise ValueError(f'{key} must be a string or null')
            concepts[name] = ConceptDefinition(**dict(row, allowed_source_fields=fields,
                                                     allowed_geometry_types=geometries,
                                                     allowed_attributes=attributes))
        if not isinstance(data['rules'], list):
            raise ValueError('rules must be a list')
        rules, rule_ids, aliases = [], set(), {}
        required = ('rule_id', 'concept', 'aliases', 'source_fields', 'attributes', 'scope',
                    'positive_examples', 'negative_examples', 'review_status')
        for row in data['rules']:
            _keys(row, required, 'rule')
            rule_id = _text(row['rule_id'], 'rule_id')
            if rule_id in rule_ids:
                raise ValueError(f'duplicate rule_id: {rule_id}')
            rule_ids.add(rule_id)
            name = _text(row['concept'], 'concept reference')
            if name not in concepts:
                raise ValueError(f'Unknown concept: {name}')
            concept = concepts[name]
            if _text(row['scope'], 'scope') not in _SCOPES:
                raise ValueError(f'Invalid scope for {rule_id}')
            if row['review_status'] != 'approved':
                raise ValueError(f'Rule {rule_id} must have approved review_status')
            fields = _list(row['source_fields'], 'source_fields')
            if not all(_source_field(field) and _field_allowed(field, concept.allowed_source_fields) for field in fields):
                raise ValueError(f'Invalid source_fields for {rule_id}')
            terms = _list(row['aliases'], 'aliases')
            normalized = tuple(_surface(term) for term in terms)
            if len(set(normalized)) != len(normalized):
                raise ValueError(f'duplicate normalized alias in {rule_id}')
            positive = _list(row['positive_examples'], 'positive_examples')
            negative = _list(row['negative_examples'], 'negative_examples')
            if not all(_surface(term) in normalized for term in positive):
                raise ValueError(f'Unmatched positive_examples for {rule_id}')
            if any(_surface(term) in normalized for term in negative):
                raise ValueError(f'Conflicting negative_examples for {rule_id}')
            attrs = row['attributes']
            if not isinstance(attrs, dict) or not set(attrs) <= set(concept.allowed_attributes):
                raise ValueError(f'Unknown attributes for {rule_id}')
            frozen = _freeze(row)
            # Detect overlapping fields, including generic vs tagged block attrs.
            for term in normalized:
                for old in aliases.get((row['scope'], term), ()):
                    overlap = any(_field_allowed(field, old['source_fields']) for field in fields) or any(
                        _field_allowed(field, fields) for field in old['source_fields'])
                    if overlap and (old['concept'] != name or old['attributes'] != frozen['attributes']):
                        raise ValueError(f'Conflicting alias {term!r} in {rule_id}')
                aliases.setdefault((row['scope'], term), []).append(frozen)
            rules.append(frozen)
        return cls(1, version, MappingProxyType(concepts), tuple(rules))

    def match(self, surface: str, source_field: str) -> tuple[NormalizationCandidate, ...]:
        """Return candidates, never decisions or formal delivery values."""
        normalized = _surface(surface)
        return tuple(
            NormalizationCandidate(
                concept=row['concept'], attributes=row['attributes'], method='offline_rule',
                rule_id=row['rule_id'], scope=row['scope'], confidence=1.0,
                evidence_classes=('registry_alias',), evidence_refs=(),
            )
            for row in self._rules
            if row['scope'] == 'global' and _field_allowed(source_field, row['source_fields'])
            and normalized in tuple(_surface(term) for term in row['aliases'])
        )

    def concept(self, name: str) -> ConceptDefinition:
        return self._concepts[name]
