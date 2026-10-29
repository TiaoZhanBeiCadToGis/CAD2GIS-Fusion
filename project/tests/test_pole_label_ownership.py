"""Drawing-local label placement must resolve ownership without nearest ties."""
import copy
import json

import pytest
from shapely.affinity import rotate, scale, translate
from shapely.geometry import Point, box

from cad2gis.field_evidence import evidence_for
from cad2gis.models import CADPrimitive, GISFeature
from cad2gis.network_postprocessor import normalize_telecom_identifiers


SETTINGS = {'typed_layer_source_labels': True, 'source_pole_semantics': True,
            'generate_standard_codes': False}


def drawing(anchor_count=3):
    # Independent isolated pairs establish the same symbol-relative placement.
    # In the final close pair, Q's text is nearer P than P's own text.
    points = [(i * 30, 40) for i in range(anchor_count)] + [(0, 0), (12, 0)]
    features, labels = [], []
    for i, (x, y) in enumerate(points):
        features.append(GISFeature(f'pole-{i}', 'PTECH', '4104011',
            geometry=Point(x, y), fixed_props={'SOURCE_LAYER': 'NEW POLE'},
            block_attrs_json=json.dumps({'symbol_bounds': [x-1, y-1, x+1, y+1]})))
        labels.append(CADPrimitive(f'label-{i}', 'TEXT', 'POLE ID', Point(x-7, y),
                                   text_content=f'EXAMPLE.AREA.P{i+1:03d}'))
    return features, labels


def normalize(features, labels):
    normalize_telecom_identifiers(features, labels, '', identifier_settings=SETTINGS)


@pytest.mark.parametrize('factor,angle,shift', [(.01, 0, (0, 0)), (1, 37, (10000, -9000)),
                                                (1000, 90, (-100, 300))])
def test_repeated_source_placement_resolves_close_poles_without_nearest_swap(factor, angle, shift):
    features, labels = drawing()
    def transform(geometry):
        return translate(rotate(scale(geometry, xfact=factor, yfact=factor, origin=(0, 0)),
                                angle, origin=(0, 0)), *shift)
    for feature in features:
        footprint = transform(box(*json.loads(feature.block_attrs_json)['symbol_bounds']))
        feature.block_attrs_json = json.dumps({'symbol_bounds': list(footprint.bounds)})
        feature.geometry = transform(feature.geometry)
    for label in labels:
        label.geometry = transform(label.geometry)
    normalize(features, labels)
    assert [f.fixed_props.get('CODE') for f in features] == [a.text_content for a in labels]
    for feature, label in zip(features[-2:], labels[-2:]):
        assert feature.fixed_props['LABEL_SOURCE'] == 'CALIBRATED_TYPED_POLE_ID_TEXT'
        evidence = evidence_for(feature, 'CODE')
        assert evidence.value == label.text_content
        assert evidence.rule_id == 'DRAWING_REPEATED_POLE_LABEL_OFFSET_V1'
        assert f'DWG_TEXT:{label.handle}' in evidence.source_refs
        assert all(f'DWG_CALIBRATION_PAIR:pole-{i}:label-{i}' in evidence.source_refs for i in range(3))
        trace = json.loads(feature.fixed_props['LABEL_ASSIGNMENT_EVIDENCE_JSON'])
        assert trace['calibration_pair_count'] == 3
        assert trace['normalized_offset_residual'] <= trace['normalized_offset_tolerance']


def test_placement_result_is_order_independent_and_preserves_existing_source_code():
    features, labels = drawing()
    normal_features, normal_labels = copy.deepcopy(features), copy.deepcopy(labels)
    normalize(normal_features, normal_labels)
    normalize(features[::-1], labels[::-1])
    assert {f.handle: f.fixed_props for f in features} == {f.handle: f.fixed_props for f in normal_features}
    features, labels = drawing()
    features[-2].fixed_props['CODE'] = 'MANUALLY.CONFIRMED.P999'
    normalize(features, labels)
    assert features[-2].fixed_props['CODE'] == 'MANUALLY.CONFIRMED.P999'


@pytest.mark.parametrize('case', ['two_anchors', 'inconsistent_anchors', 'wrong_symbol_scale',
                                 'wrong_layer', 'duplicate_token', 'competing_pole', 'layout_text'])
def test_placement_calibration_does_not_force_unproven_ownership(case):
    features, labels = drawing(anchor_count=2 if case == 'two_anchors' else 3)
    if case == 'inconsistent_anchors':
        labels[1].geometry = translate(labels[1].geometry, yoff=.5)
    elif case == 'wrong_symbol_scale':
        features[-2].block_attrs_json = json.dumps({'symbol_bounds': [-2, -2, 2, 2]})
    elif case == 'wrong_layer':
        labels[-2].layer = 'FAT'
    elif case == 'duplicate_token':
        labels.append(CADPrimitive('duplicate', 'TEXT', 'POLE ID', Point(400, 400),
                                   text_content=labels[-2].text_content))
    elif case == 'competing_pole':
        other = copy.deepcopy(features[-2]); other.handle = 'coincident'; features.append(other)
    elif case == 'layout_text':
        labels[-2].block_attrs['layout_role'] = 'LEGEND'
    target = next(f for f in features if f.geometry.equals(Point(0, 0)))
    normalize(features, labels)
    assert not target.fixed_props.get('CODE')


def test_two_supported_placement_patterns_keep_a_symmetric_pair_unresolved():
    features, labels = drawing()
    features[-1].geometry = Point(14, 0)
    features[-1].block_attrs_json = json.dumps({'symbol_bounds': [13, -1, 15, 1]})
    labels[-1].geometry = Point(7, 0)
    for i in range(3):
        x = i * 30
        features.append(GISFeature(f'mirrored-{i}', 'PTECH', '4104011', geometry=Point(x, 100),
            fixed_props={'SOURCE_LAYER': 'NEW POLE'},
            block_attrs_json=json.dumps({'symbol_bounds': [x-1, 99, x+1, 101]})))
        labels.append(CADPrimitive(f'mirrored-text-{i}', 'TEXT', 'POLE ID', Point(x+7, 100),
                                   text_content=f'EXAMPLE.AREA.P{i+101}'))
    normalize(features, labels)
    assert not features[3].fixed_props.get('CODE')
    assert not features[4].fixed_props.get('CODE')
