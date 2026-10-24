from shapely.geometry import Point
from fusion_test_helpers import feature
import pytest


def test_summary_address_postal_and_title_city_without_office_address():
    from cad2gis.drawing_address import extract_drawing_address, apply_drawing_address
    rows = [dict(text='HUTABOHU, LIMBOTO BARAT, GORONTALO REGENCY, GORONTALO 96218',
                 layer='DESIGN SUMMARY', context='PAPERSPACE_TEXT', source_ref='S1'),
            dict(text='Green Office Park, Tangerang 15345', context='PAPERSPACE_BLOCK',
                 layer='COMPANY', source_ref='OFFICE')]
    result = extract_drawing_address(rows)
    b = feature('BOITE', 'B1', Point(0, 0), {})
    apply_drawing_address([b], result)
    assert b.fixed_props['CODE_POSTAL'] == '96218'
    assert b.fixed_props['ADRESSSE'].startswith('HUTABOHU')
    assert not b.fixed_props.get('VILLE')
    assert 'S1' in b.fixed_props['FIELD_EVIDENCE_JSON']
    assert 'OFFICE' not in b.fixed_props['FIELD_EVIDENCE_JSON']


def test_explicit_city_and_conflicting_places_do_not_guess():
    from cad2gis.drawing_address import extract_drawing_address
    base = dict(context='TITLE_BLOCK', source_ref='T1', text='URBAN COMMUNITY OF Agadir')
    assert extract_drawing_address([base])['city'] == 'Agadir'
    other = dict(base, text='URBAN COMMUNITY OF Rabat', source_ref='T2')
    assert not extract_drawing_address([base, other]).get('city')


def test_existing_source_address_preserved_and_withdrawn_default_invalidates():
    from cad2gis.drawing_address import extract_drawing_address, apply_drawing_address
    b = feature('BOITE', 'B1', Point(0, 0), {'ADRESSSE': 'Manual address'})
    result = extract_drawing_address([dict(context='TITLE_BLOCK', source_ref='T1', text='URBAN COMMUNITY OF Agadir')])
    apply_drawing_address([b], result)
    assert b.fixed_props['ADRESSSE'] == 'Manual address'
    assert b.fixed_props['VILLE'] == 'Agadir'
    apply_drawing_address([b], {})
    assert not b.fixed_props.get('VILLE')
    assert b.fixed_props['ADRESSSE'] == 'Manual address'
def test_explicit_administrative_caption_can_supply_city_without_title_partition():
    from cad2gis.drawing_address import extract_drawing_address
    result = extract_drawing_address([{'text': 'URBAN COMMUNITY OF Agadir',
        'source_ref': 'TEXT:1', 'context': 'PHYSICAL'}])
    assert result['city'] == 'Agadir'


@pytest.mark.parametrize('caption', ['URBAN COMMUNITY OF  Agadir', 'COMMUNE: Agadir', 'MUNICIPALITY: Agadir'])
def test_explicit_municipality_caption_fills_official_fields_with_its_own_evidence(caption):
    from cad2gis.drawing_address import extract_drawing_address, apply_drawing_address
    from cad2gis.field_evidence import evidence_for
    result = extract_drawing_address([
        dict(text=caption, source_ref='DWG_TEXT:M1', context='TITLE_BLOCK'),
        dict(text='CITY: Some city', source_ref='DWG_TEXT:C1', context='TITLE_BLOCK'),
    ])
    objects = [feature(layer, layer, Point(0, 0), {}) for layer in ['IMB', 'SITE', 'BOITE']]
    apply_drawing_address(objects, result)
    for item in objects[:2]:
        assert item.fixed_props['COMMUNE'] == 'Agadir'
        assert evidence_for(item, 'COMMUNE').source_refs == ('DWG_TEXT:M1',)
    assert 'COMMUNE' not in objects[2].fixed_props


def test_city_caption_cannot_assert_municipal_jurisdiction():
    from cad2gis.drawing_address import extract_drawing_address, apply_drawing_address
    item = feature('IMB', 'I1', Point(0, 0), {})
    result = extract_drawing_address([dict(text='CITY: Agadir', source_ref='C1')])
    apply_drawing_address([item], result)
    assert item.fixed_props['VILLE'] == 'Agadir'
    assert not item.fixed_props.get('COMMUNE')


def test_conflicting_municipality_captions_withdraw_only_rule_owned_value():
    from cad2gis.drawing_address import extract_drawing_address, apply_drawing_address
    rows = [dict(text='COMMUNE: Agadir', source_ref='M1')]
    generated = feature('IMB', 'I1', Point(0, 0), {})
    manual = feature('SITE', 'S1', Point(0, 0), {'COMMUNE': 'Manual municipality'})
    apply_drawing_address([generated, manual], extract_drawing_address(rows))
    assert generated.fixed_props['COMMUNE'] == 'Agadir'
    rows.append(dict(text='COMMUNE: Rabat', source_ref='M2'))
    result = extract_drawing_address(rows)
    assert 'AMBIGUOUS_TITLE_MUNICIPALITY' in result['conflicts']
    apply_drawing_address([generated, manual], result)
    assert not generated.fixed_props.get('COMMUNE')
    assert manual.fixed_props['COMMUNE'] == 'Manual municipality'


def test_withdrawn_municipality_source_preserves_a_later_manual_edit():
    from cad2gis.drawing_address import extract_drawing_address, apply_drawing_address
    from cad2gis.field_evidence import evidence_for
    result = extract_drawing_address([dict(text='COMMUNE: Agadir', source_ref='M1')])
    generated = feature('IMB', 'I1', Point(0, 0), {})
    edited = feature('SITE', 'S1', Point(0, 0), {})
    apply_drawing_address([generated, edited], result)
    assert generated.fixed_props['COMMUNE'] == 'Agadir'
    edited.fixed_props['COMMUNE'] = 'Surveyed municipality'
    apply_drawing_address([generated, edited], {})
    assert not generated.fixed_props.get('COMMUNE')
    assert edited.fixed_props['COMMUNE'] == 'Surveyed municipality'
    assert evidence_for(edited, 'COMMUNE') is None
