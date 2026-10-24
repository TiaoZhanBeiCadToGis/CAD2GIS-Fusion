import ezdxf
from cad2gis.intake_location import location_evidence


def test_explicit_city_and_north_keep_source_evidence():
    doc = ezdxf.new()
    entity = doc.modelspace().add_text('CITY: AGADIR')
    result = location_evidence(doc, {'embedded_geodata': {'epsg': 26192,
        'north_direction': [1, 0], 'reference_point': [100000, 390000], 'coordinate_type': 1}})
    assert result['region']['label'] == 'AGADIR'
    assert entity.dxf.handle in result['region']['source_refs'][0]
    assert result['orientation']['clockwise_from_y_degrees'] == 90
    assert result['orientation']['status'] == 'declared'
    assert result['anchor']['status'] == 'declared_reference'


def test_numeric_guess_never_becomes_declared_location():
    result = location_evidence(ezdxf.new(), {'coord_type': 'web_mercator_likely',
        'center': [13684127, 67142], 'candidate_epsg': []})
    assert result['region']['status'] == 'unknown'
    assert result['orientation']['status'] == 'unknown'
    assert result['anchor'] is None


def test_conflicting_cities_are_not_picked_arbitrarily():
    doc = ezdxf.new()
    for name in ['CITY: AGADIR', 'CITY: RABAT']:
        doc.modelspace().add_text(name)
    result = location_evidence(doc, {})
    assert result['region']['status'] == 'conflict'
    assert result['region']['label'] == '地区线索冲突'
