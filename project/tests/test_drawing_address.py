from shapely.geometry import Point
from fusion_test_helpers import feature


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
