import copy
import pytest
from shapely.geometry import Point
from cad2gis.models import CADPrimitive
from cad2gis.config import AppConfig
from cad2gis.profile_layers import resolve_parsed_config
from cad2gis.profile_source_variables import extract_source_variables
from cad2gis.topology_tree import parse_dmph_identity, extract_dmph_roots
from cad2gis.evidence_inference_enrichment import enrich_evidence_inferred_fields
from cad2gis.field_evidence import evidence_for
from fusion_test_helpers import feature
from test_profile_layers import homepass_evidence


def declaration(handle, **attrs):
    return CADPrimitive(handle, 'INSERT', 'TITLE', Point(0, 0), block_attrs=attrs)


@pytest.mark.parametrize('prefix', ['DMPH', 'NOVA', 'ALPHA', 'CITY9'])
def test_hierarchy_parser_preserves_current_namespace(prefix):
    assert parse_dmph_identity(f'{prefix}-7.088.Z09') == (f'{prefix}-7.088', 'Z', 9)
    assert extract_dmph_roots(f'{prefix}-7.088.Z09') == {f'{prefix}-7.088'}


@pytest.mark.parametrize('project', ['NOVA-88', 'ALPHA-9'])
def test_new_drawing_binds_only_its_explicit_variables(tmp_path, project):
    source = tmp_path / 'new.dxf'; source.write_text(project)
    p, a = homepass_evidence()
    p += [declaration('title', EVIDENCE_SCOPE='PROJECT', PROJECT_CODE=project, REGION_CODE='NEW-REGION'),
          declaration('root', EVIDENCE_SCOPE='ROOT_BINDING', TREE_ROOT='NOVA-7.088', ROOT_CODE='FDT-91')]
    cfg = resolve_parsed_config(AppConfig().load(), source, p, a)
    delivery = cfg.get('telecom_delivery')
    assert delivery['cable_delivery']['project_code'] == project
    assert delivery['cable_delivery']['root_bindings'] == {'NOVA-7.088': 'FDT-91'}
    assert delivery['homepass_code_prefix'] == project + '-BAT'
    assert delivery['region_code'] == 'NEW-REGION'
    assert not delivery.get('reviewed_fat_defaults')
    assert not delivery.get('homepass_allow_ordered_open_area_closure')
    assert cfg.get('profile_resolution')['source_variables']['variables']['project_code']['evidence'][0]['handle'] == 'title'
    # A reused effective config must not keep any of those values.
    source.write_text('next drawing')
    q, b = homepass_evidence()
    clean = resolve_parsed_config(cfg, source, q, b)
    assert not clean.get('telecom_delivery').get('cable_delivery', {}).get('project_code')
    assert not clean.get('telecom_delivery').get('cable_delivery', {}).get('root_bindings')


@pytest.mark.parametrize('other', ['FOREIGN', '', '{old}', '../old'])
def test_conflicting_or_invalid_declarations_abstain(other):
    rows = [declaration('a', EVIDENCE_SCOPE='PROJECT', PROJECT_CODE='NOVA'),
            declaration('b', EVIDENCE_SCOPE='PROJECT', PROJECT_CODE=other)]
    record = extract_source_variables(rows)['variables']['project_code']
    assert record['status'] == 'CONFLICT' and record['value'] is None


def test_unscoped_text_and_ambiguous_root_bindings_never_authorize():
    rows = [declaration('title', PROJECT_CODE='OLD'),
            declaration('a', EVIDENCE_SCOPE='ROOT_BINDING', TREE_ROOT='A-1.02', ROOT_CODE='FDT-5'),
            declaration('b', EVIDENCE_SCOPE='ROOT_BINDING', TREE_ROOT='B-2.03', ROOT_CODE='FDT-5')]
    report = extract_source_variables(rows)
    assert not report['variables']
    assert all(row['status'] == 'CONFLICT' for row in report['root_bindings'].values())


@pytest.mark.parametrize('capacity,height', [(8, 7), (32, 11), (64, 9.5)])
def test_templates_reextract_values_without_project_review(capacity, height):
    from test_evidence_inference_enrichment import CONFIG
    cfg = copy.deepcopy(CONFIG); cfg.pop('decision_source')
    pole = feature('PTECH', 'P', Point(0, 0), {'TYPE': 'APPUI', 'SOURCE_LAYER': f'NEW POLE {height}'})
    box = feature('BOITE', 'B', Point(0, 0), {'TYPE': 'FAT', 'CAPACITE': capacity})
    enrich_evidence_inferred_fields([pole, box], cfg)
    assert pole.fixed_props['HAUTEUR_APPUI'] == height
    assert box.fixed_props['REF_BPE'] == f'FAT {capacity}F'
    assert 'NATURE' not in pole.fixed_props
    assert 'FABRIQUANT' not in box.fixed_props
    assert not any('PROFILE_REVIEW' in ref for ref in evidence_for(pole, 'HAUTEUR_APPUI').source_refs)


def test_missing_template_variables_do_not_use_old_capacity():
    box = feature('BOITE', 'B', Point(0, 0), {'TYPE': 'FAT'})
    enrich_evidence_inferred_fields([box], {'boite': {'product_template': '{type} {capacity}F'}})
    assert 'REF_BPE' not in box.fixed_props


def test_zone_template_requires_current_strict_identity():
    from cad2gis.field_evidence import FieldEvidence, attach_field_evidence
    zone = feature('ZNRO', 'Z', Point(0, 0), {'CODE': 'NEW-CITY'})
    cfg = {'zones': {'identity': {'plate_code_patterns': [r'^(?P<plate>.+)$'], 'nro_code_template': 'NRO-{plate_code}'}}}
    enrich_evidence_inferred_fields([zone], cfg)
    assert 'REF_NRO' not in zone.fixed_props
    attach_field_evidence(zone, FieldEvidence('CODE', 'NEW-CITY', 'SOURCE_STRICT', 'SOURCE', 'CAD_ATTRIBUTE', ('DWG:Z:CODE',), 1.0, 'OBJECT'))
    enrich_evidence_inferred_fields([zone], cfg)
    assert zone.fixed_props['REF_NRO'] == 'NRO-NEW-CITY'


def test_real_dxf_parser_preserves_declaration_contract(tmp_path):
    import ezdxf
    from cad2gis.input_parser import parse_dxf
    doc = ezdxf.new(); block = doc.blocks.new('PROJECT_DECLARATION'); block.add_point((0, 0))
    ref = doc.modelspace().add_blockref(block.name, (0, 0))
    ref.add_attrib('EVIDENCE_SCOPE', 'PROJECT', (0, 0))
    ref.add_attrib('PROJECT_CODE', 'NEW-ACTUAL', (0, 0))
    path = tmp_path / 'declaration.dxf'; doc.saveas(path)
    primitives, _ = parse_dxf(str(path))
    record = extract_source_variables(primitives)['variables']['project_code']
    assert record['value'] == 'NEW-ACTUAL'
    assert record['evidence'][0]['handle'] == ref.dxf.handle
