"""Task 1 contracts: sidecar evidence, fail-closed registry and config cloning."""
from copy import deepcopy
from dataclasses import FrozenInstanceError, replace
import json
from pathlib import Path

import pytest

from cad2gis.semantic_normalization.models import (
    DecisionStatus, SourceTerm, NormalizationCandidate, NormalizationRecord,
    SemanticView, stable_record_id,
)


def candidate(method='offline_rule', **kwargs):
    values = dict(concept='optical_cable', attributes={'fiber_count': 24},
                  method=method, rule_id='cable.zh.v1', scope='global',
                  confidence=0.98, evidence_classes=['text'], evidence_refs=['text:A'])
    values.update(kwargs)
    return NormalizationCandidate(**values)


def record(decision=DecisionStatus.ACCEPTED, **kwargs):
    values = dict(record_id=stable_record_id('sha', 'Model', 'A', 'text_content', '光缆２４芯'),
                  source_handle='A', source_layout='Model', source_field='text_content',
                  raw_value='光缆２４芯', normalized_surface='光缆24芯', language_hints=['zh'],
                  candidates=[candidate()], decision=decision, decision_reason='TEST',
                  registry_version='1.0.0')
    values.update(kwargs)
    return NormalizationRecord(**values)


def test_record_id_separates_layout_and_field():
    args = ['sha', 'Model', 'A', 'text_content', '光缆２４芯']
    original = stable_record_id(*args)
    assert original == stable_record_id(*args)
    assert len(original) == 64
    for index in range(5):
        changed = args.copy()
        changed[index] += 'x'
        assert stable_record_id(*changed) != original
    assert stable_record_id('a|b', 'c', 'd', 'e', 'f') != stable_record_id('a', 'b|c', 'd', 'e', 'f')
    assert stable_record_id('sha', 'Model', 'A', 'text', '２４') != stable_record_id('sha', 'Model', 'A', 'text', '24')


def test_record_json_round_trip_preserves_raw_evidence():
    original = record()
    payload = original.to_dict()
    assert isinstance(payload['candidates'], list)
    assert isinstance(payload['language_hints'], list)
    restored = NormalizationRecord.from_dict(json.loads(json.dumps(payload, ensure_ascii=False)))
    assert restored == original
    assert restored.raw_value == '光缆２４芯'
    assert isinstance(restored.candidates, tuple)
    assert restored.decision is DecisionStatus.ACCEPTED


def test_view_exposes_only_accepted_candidates():
    accepted = record()
    review = record(DecisionStatus.REVIEW_REQUIRED, candidates=[candidate('llm')])
    rejected = record(DecisionStatus.REJECTED)
    paper = replace(accepted, source_layout='Layout1', candidates=(candidate(concept='pole'),))
    records = [accepted, review, rejected, paper]
    view = SemanticView.from_records(records)
    records.clear()
    assert view.accepted_candidates_for('A') == accepted.candidates
    assert view.has_concept('A', 'optical_cable')
    assert not view.has_concept('A', 'pole')
    assert view.has_concept('A', 'pole', 'Layout1')
    assert view.accepted_candidates_for('missing') == ()


def test_frozen_records_defensively_copy_mutable_inputs():
    attributes = {'nested': {'values': [1, 2]}}
    item = candidate(attributes=attributes)
    attributes['nested']['values'].append(3)
    assert item.attributes['nested']['values'] == (1, 2)
    with pytest.raises(TypeError):
        item.attributes['nested']['extra'] = True
    with pytest.raises(FrozenInstanceError):
        record().raw_value = 'changed'
    assert deepcopy(record()) == record()
    source = SourceTerm('sha', 'A', 'Model', 'block_attrs:LABEL', '原值', 'Point')
    with pytest.raises(FrozenInstanceError):
        source.raw_value = 'changed'


def test_record_defaults_to_review_and_invalid_status_is_rejected():
    data = record().to_dict()
    data.pop('decision')
    assert NormalizationRecord.from_dict(data).decision is DecisionStatus.REVIEW_REQUIRED
    data['decision'] = 'accept'
    with pytest.raises(ValueError):
        NormalizationRecord.from_dict(data)


def registry_data():
    return {
        'schema_version': 1, 'registry_version': '1.0.0',
        'concepts': [{'name': 'optical_cable', 'allowed_source_fields': ['text_content', 'layer'],
                      'allowed_geometry_types': ['LineString', 'Point'], 'target_layer': 'CABLE',
                      'target_code': '', 'subtype': '', 'allowed_attributes': ['fiber_count']}],
        'rules': [{'rule_id': 'cable.en.v1', 'concept': 'optical_cable', 'aliases': ['Optical Cable'],
                   'source_fields': ['text_content'], 'attributes': {}, 'scope': 'global',
                   'positive_examples': ['Optical Cable'], 'negative_examples': ['sling wire', '24'],
                   'review_status': 'approved'}],
    }


def load_registry(tmp_path, data=None):
    from cad2gis.semantic_normalization.registry import NormalizationRegistry
    path = tmp_path / 'registry.json'
    path.write_text(json.dumps(data if data is not None else registry_data()), encoding='utf-8')
    return NormalizationRegistry.load(path)


def test_registry_rejects_unknown_concept(tmp_path):
    data = registry_data()
    data['rules'][0]['concept'] = 'invented'
    with pytest.raises(ValueError, match='concept'):
        load_registry(tmp_path, data)


def test_registry_rejects_duplicate_conflicting_alias(tmp_path):
    data = registry_data()
    data['concepts'].append(dict(data['concepts'][0], name='other'))
    data['rules'].append(dict(data['rules'][0], rule_id='other.v1', concept='other', aliases=['ＯＰＴＩＣＡＬ  cable']))
    with pytest.raises(ValueError, match='alias'):
        load_registry(tmp_path, data)


@pytest.mark.parametrize('mutation', [
    lambda d: d.update(schema_version=2),
    lambda d: d.update(schema_version=True),
    lambda d: d.update(registry_version=''),
    lambda d: d['rules'].append(dict(d['rules'][0])),
    lambda d: d['rules'][0].pop('scope'),
    lambda d: d['rules'][0].update(scope='all'),
    lambda d: d['rules'][0].update(positive_examples=[]),
    lambda d: d['rules'][0].pop('negative_examples'),
    lambda d: d['rules'][0].update(attributes={'invented': 24}),
    lambda d: d['rules'][0].update(source_fields=['invented']),
    lambda d: d['rules'][0].update(review_status='pending'),
    lambda d: d['rules'][0].update(aliases='Optical Cable'),
    lambda d: d['rules'][0].update(negative_examples=['Optical Cable']),
    lambda d: d['rules'][0].update(positive_examples=['does not match']),
    lambda d: d['concepts'][0].update(target_layer='invented'),
])
def test_registry_rejects_malformed_rules_without_partial_load(tmp_path, mutation):
    data = registry_data()
    mutation(data)
    with pytest.raises(ValueError):
        load_registry(tmp_path, data)


def test_registry_matching_is_exact_scoped_and_unknown_is_empty(tmp_path):
    registry = load_registry(tmp_path)
    matched = registry.match('ＯＰＴＩＣＡＬ  CABLE', 'text_content')
    assert len(matched) == 1
    assert matched[0].concept == 'optical_cable'
    assert registry.match('Optical Cable', 'block_name') == ()
    assert registry.match('unseen Optical Cable text', 'text_content') == ()
    assert registry.match('24', 'text_content') == ()
    with pytest.raises(KeyError):
        registry.concept('unknown')
    assert deepcopy(registry).match('optical cable', 'text_content') == matched


def test_registry_rejects_duplicate_json_keys(tmp_path):
    from cad2gis.semantic_normalization.registry import NormalizationRegistry
    path = tmp_path / 'registry.json'
    path.write_text('{"schema_version":2,"schema_version":1}', encoding='utf-8')
    with pytest.raises(ValueError, match='duplicate'):
        NormalizationRegistry.load(path)


def test_app_config_loads_versioned_registry(tmp_path):
    from cad2gis.config import AppConfig
    config = AppConfig().load()
    assert config.semantic_normalization_registry.schema_version == 1
    assert config.semantic_normalization_registry.registry_version == '1.0.0'
    assert config.profile_base().semantic_normalization_registry.match('光缆', 'text_content')
    (tmp_path / 'semantic_normalization.json').write_text('{"schema_version":99}', encoding='utf-8')
    with pytest.raises(Exception, match='semantic|归一化'):
        AppConfig(str(tmp_path)).load()


@pytest.mark.parametrize('term', ['盒', '箱', '节点', '24', 'sling wire', '钢绞线', 'power cable'])
def test_seed_registry_abstains_on_ambiguous_or_non_optical_terms(term):
    from cad2gis.config import AppConfig
    assert AppConfig().load().semantic_normalization_registry.match(term, 'text_content') == ()


def test_models_do_not_change_real_cad_evidence():
    from cad2gis.models import CADPrimitive
    from shapely.geometry import Point
    primitive = CADPrimitive('A', 'INSERT', '原始图层', Point(1, 2),
                             text_content='光缆２４芯', block_name='原始块',
                             block_attrs={'LABEL': '原值'}, xdata={'app': [1, '值']},
                             attributes={'layout': 'Layout1'})
    before = deepcopy(primitive)
    source = SourceTerm('sha', primitive.handle, primitive.attributes['layout'],
                        'text_content', primitive.text_content, primitive.geometry_type_name)
    item = record(source_layout=source.source_layout, raw_value=source.raw_value,
                  candidates=[candidate(attributes=primitive.block_attrs)])
    item.to_dict()['candidates'][0]['attributes']['LABEL'] = 'changed'
    SemanticView.from_records([item])
    assert primitive == before
    assert primitive.geometry.wkb == before.geometry.wkb


def test_registry_scoped_rule_cannot_be_used_globally(tmp_path):
    data = registry_data()
    data['rules'][0]['scope'] = 'drawing'
    assert load_registry(tmp_path, data).match('Optical Cable', 'text_content') == ()


def test_registry_rejects_conflicting_attributes_and_overlapping_tagged_fields(tmp_path):
    data = registry_data()
    data['concepts'][0]['allowed_source_fields'] = ['block_attrs']
    data['rules'][0].update(source_fields=['block_attrs'], attributes={'fiber_count': 24})
    data['rules'].append(dict(data['rules'][0], rule_id='other', source_fields=['block_attrs:LABEL'],
                              attributes={'fiber_count': 48}))
    with pytest.raises(ValueError, match='alias'):
        load_registry(tmp_path, data)


@pytest.mark.parametrize('value', [[], {}, None, 1])
def test_registry_rejects_non_string_scope(tmp_path, value):
    data = registry_data()
    data['rules'][0]['scope'] = value
    with pytest.raises(ValueError):
        load_registry(tmp_path, data)


def test_app_config_custom_registry_path_and_failed_reload(tmp_path):
    from cad2gis.config import AppConfig
    from cad2gis.exceptions import ConfigError
    data = registry_data()
    data['registry_version'] = '2.0.0'
    path = tmp_path / 'custom.json'
    path.write_text(json.dumps(data), encoding='utf-8')
    (tmp_path / 'default_config.yaml').write_text('semantic_normalization_registry: custom.json\n')
    config = AppConfig(str(tmp_path)).load()
    assert config.semantic_normalization_registry.registry_version == '2.0.0'
    path.write_text('{}')
    with pytest.raises(ConfigError):
        config.load()
    assert config.semantic_normalization_registry is None


@pytest.mark.parametrize('kwargs', [
    {'method': []}, {'concept': {}}, {'source_handle': []}, {'raw_value': {}},
])
def test_models_reject_mutable_scalar_fields(kwargs):
    with pytest.raises(ValueError):
        if 'method' in kwargs or 'concept' in kwargs:
            candidate(**kwargs)
        else:
            record(**kwargs)


def test_concept_definition_cannot_retain_mutable_scalar_values():
    from cad2gis.semantic_normalization.models import ConceptDefinition
    for name in ('name', 'target_layer', 'target_code', 'subtype'):
        values = dict(name='cable', allowed_source_fields=['text_content'],
                      allowed_geometry_types=['Point'], target_layer=None,
                      target_code=None, subtype=None, allowed_attributes=[])
        values[name] = []
        with pytest.raises(ValueError, match=name):
            ConceptDefinition(**values)
