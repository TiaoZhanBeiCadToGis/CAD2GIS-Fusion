import json

import ezdxf
from shapely.geometry import LineString

from fusion_test_helpers import feature
from cad2gis.field_evidence import evidence_for, field_evidence_history


def cable(points=((0, 0), (10, 0)), **props):
    return feature('CABLE', 'C1', LineString(points), {'CODE': 'C1', 'CAPACITE': 24, **props})


def infra(code, points, **props):
    return feature('INFRASTRUCTURE', code, LineString(points), {'CODE': code, **props})


def enrich(items, config=None, rows=()):
    from cad2gis.auxiliary_field_enrichment import enrich_auxiliary_fields
    return enrich_auxiliary_fields(items, config=config, text_rows=rows)


def test_primary_carrier_and_complete_relations_without_nearest_guess():
    c = cable()
    items = [c, infra('I2', [(0, 0), (4, 0)], TYPE='AERIEN'),
             infra('I1', [(4, 0), (10, 0)], TYPE='AERIEN'),
             infra('CROSS', [(5, -1), (5, 1)]),
             infra('NEAR', [(0, .1), (10, .1)])]
    enrich(items)
    assert c.fixed_props['CODE_INFRA'] == 'I1'
    assert c.fixed_props['MODE_POSE'] == 'AERIEN'
    assert {r['code'] for r in json.loads(c.fixed_props['CARRIER_RELATIONS_JSON'])} == {'I1', 'I2'}
    before = field_evidence_history(c)
    enrich(items)
    assert field_evidence_history(c) == before


def test_equal_overlap_tie_stable_and_existing_manual_preserved():
    c = cable(CODE_INFRA='MANUAL')
    items = [c, infra('I2', [(0, 0), (10, 0)]), infra('I1', [(0, 0), (10, 0)])]
    assert enrich(items)['conflicts']
    assert c.fixed_props['CODE_INFRA'] == 'MANUAL'
    c.fixed_props.pop('CODE_INFRA')
    enrich(items)
    assert c.fixed_props['CODE_INFRA'] == 'I1'


def test_source_table_mode_propagates_only_to_derived_carrier():
    c = cable(SOURCE_CABLE_HANDLES='["H1"]')
    i = infra('I1', [(0, 0), (10, 0)], SOURCE_CABLE_HANDLE='H1', SEMANTIC_STATUS='DERIVED_FROM_CABLE')
    row = {'text': '(FO CABLE AERIAL 24/2T)', 'layer': 'DESIGN SUMMARY',
           'context': 'PAPERSPACE_TEXT', 'source_ref': 'TEXT:T1'}
    enrich([c, i], rows=[row])
    assert c.fixed_props['MODE_POSE'] == i.fixed_props['TYPE'] == 'AERIEN'
    assert evidence_for(c, 'MODE_POSE').evidence_level == 'RULE_INFERRED'
    assert 'TEXT:T1' in evidence_for(c, 'MODE_POSE').source_refs


def test_conflicting_modes_do_not_default_and_owned_relation_expires():
    c = cable()
    i1 = infra('I1', [(0, 0), (10, 0)], TYPE='AERIEN')
    enrich([c, i1])
    i2 = infra('I2', [(0, 0), (10, 0)], TYPE='SOUTERRAIN')
    enrich([c, i1, i2])
    assert not c.fixed_props.get('MODE_POSE')
    enrich([c])
    assert not c.fixed_props.get('CODE_INFRA')


def test_defaults_are_opt_in_and_product_catalog_requires_complete_match():
    c = cable(MODE_POSE='AERIEN', MODULO=12)
    enrich([c])
    assert not c.fixed_props.get('FABRIQUANT')
    config = {'decision_source': 'REVIEW', 'defaults': {'CABLE': {'FABRIQUANT': 'FiberHome', 'TYPE_FIBRE': 'G652'}},
              'catalog': [{'match': {'FABRIQUANT': 'FiberHome', 'CAPACITE': 24, 'MODE_POSE': 'AERIEN', 'MODULO': 12},
                           'values': {'REF_PRODUIT': 'TEST-SKU', 'DIAMETRE': 9.5}, 'source_ref': 'TEST_DATASHEET'}]}
    enrich([c], config)
    assert c.fixed_props['DIAMETRE'] == 9.5
    assert evidence_for(c, 'FABRIQUANT').evidence_level == 'PROFILE_DEFAULT'
    assert evidence_for(c, 'DIAMETRE').evidence_level == 'RULE_INFERRED'
    c.fixed_props['CAPACITE'] = 48
    enrich([c], config)
    assert not c.fixed_props.get('DIAMETRE')
    assert not c.fixed_props.get('REF_PRODUIT')


def test_duplicate_carrier_codes_and_source_zero_diameter_not_overwritten():
    c = cable(DIAMETRE=0)
    items = [c, infra('I1', [(0, 0), (4, 0)]), infra('I1', [(4, 0), (10, 0)])]
    enrich(items)
    assert not c.fixed_props.get('CODE_INFRA')
    assert c.fixed_props['DIAMETRE'] == 0


def test_sling_wire_composition_not_fibre_or_fake_duct_count():
    i = infra('I1', [(0, 0), (10, 0)], TYPE='AERIEN', SOURCE_SUBTYPE='SLING_WIRE')
    enrich([i])
    assert i.fixed_props['COMPOSITION'] == 'SLING WIRE'
    assert not i.fixed_props.get('CAPACITE')


def test_direct_paperspace_text_is_retained_as_audit_evidence():
    from cad2gis.project_participants import extract_embedded_text_evidence
    doc = ezdxf.new()
    layout = doc.layouts.new('SUMMARY')
    layout.add_text('(FO CABLE AERIAL 24/2T)', dxfattribs={'layer': 'DESIGN SUMMARY'})
    rows = extract_embedded_text_evidence(doc)
    assert any(r['text'] == '(FO CABLE AERIAL 24/2T)' and r['layer'] == 'DESIGN SUMMARY' for r in rows)


def test_status_conflict_never_erases_manual_value():
    from cad2gis.deployment_status import apply_deployment_status
    c = cable(STATUT='DEPLOYE', SOURCE_LAYER='EXISTING NEW')
    config = {'enabled': True, 'source_terms': {'DEPLOYE': ['EXISTING'], 'EN PROJET': ['NEW']}}
    assert apply_deployment_status([c], config).conflicts
    assert c.fixed_props['STATUT'] == 'DEPLOYE'


def test_status_default_does_not_overwrite_unledgered_value():
    from cad2gis.deployment_status import apply_deployment_status
    c = cable(STATUT='DEPLOYE')
    apply_deployment_status([c], {'enabled': True, 'design_default': 'EN PROJET', 'default_layers': ['CABLE']})
    assert c.fixed_props['STATUT'] == 'DEPLOYE'


def test_status_same_value_does_not_downgrade_source_to_default():
    from cad2gis.deployment_status import apply_deployment_status
    from cad2gis.field_evidence import attach_field_evidence, FieldEvidence
    c = cable(STATUT='EN PROJET')
    ev = FieldEvidence('STATUT','EN PROJET','SOURCE_STRICT','SOURCE','CAD_TEXT',('T1',),1,'OBJECT')
    attach_field_evidence(c, ev)
    apply_deployment_status([c], {'enabled': True, 'design_default': 'EN PROJET', 'default_layers': ['CABLE']})
    assert evidence_for(c, 'STATUT') == ev


def test_non_optical_does_not_receive_optical_defaults():
    c = cable(TYPE_CABLE='SLING_WIRE')
    enrich([c], {'decision_source': 'REVIEW', 'defaults': {'CABLE': {'TYPE_FIBRE': 'G652'}}})
    assert not c.fixed_props.get('TYPE_FIBRE')


def test_existing_status_is_validated_against_matching_explicit_layer():
    from cad2gis.deployment_status import apply_deployment_status
    c = cable(STATUT='DEPLOYE', SOURCE_LAYER='EXISTING POLE')
    apply_deployment_status([c], {'enabled': True, 'source_terms': {'DEPLOYE': ['EXISTING']}})
    assert evidence_for(c, 'STATUT').evidence_level == 'SOURCE_STRICT'


def test_withdrawn_manufacturer_default_invalidates_dependent_catalog_in_same_pass():
    c = cable(MODE_POSE='AERIEN', MODULO=12)
    config = {'decision_source': 'REVIEW', 'defaults': {'CABLE': {'FABRIQUANT': 'FiberHome'}},
              'catalog': [{'match': {'FABRIQUANT': 'FiberHome', 'CAPACITE': 24, 'MODE_POSE': 'AERIEN', 'MODULO': 12},
                           'values': {'DIAMETRE': 9.5}, 'source_ref': 'TEST_DATASHEET'}]}
    enrich([c], config)
    assert c.fixed_props['DIAMETRE'] == 9.5
    config['defaults'] = {}
    enrich([c], config)
    assert not c.fixed_props.get('FABRIQUANT')
    assert not c.fixed_props.get('DIAMETRE')
