import pytest


def google(postcode='96218', country='ID'):
    parts = [{'long_name': 'Indonesia', 'short_name': country, 'types': ['country']},
             {'long_name': 'Gorontalo Province', 'types': ['administrative_area_level_1']}]
    if postcode:
        parts.append({'long_name': postcode, 'types': ['postal_code']})
    return {'status': 'OK', 'results': [{'address_components': parts, 'formatted_address': 'Address',
                                       'place_id': 'P1', 'geometry': {'location_type': 'APPROXIMATE'}}]}


def osm(postcode='96218', country='id'):
    return {'address': {'postcode': postcode, 'country_code': country, 'state': 'Gorontalo',
                        'village': 'Hutabohu'}, 'display_name': 'Hutabohu, Indonesia',
            'osm_type': 'way', 'osm_id': 123, 'importance': .99, 'licence': 'OSM contributors'}


def client(payloads, **kwargs):
    from cad2gis.reverse_geocoding import ReverseGeocoder
    calls = []
    def request(url, headers, timeout):
        calls.append(url)
        result = payloads[len(calls)-1]
        if isinstance(result, Exception):
            raise result
        return result
    return ReverseGeocoder(transport=request, sleep=lambda _: None, **kwargs), calls


def test_offline_default_and_invalid_coordinates_never_call_network():
    c, calls = client([])
    assert c.lookup(1, 2).status == 'DISABLED'
    for lat, lon in [(91, 2), (1, 181), (float('nan'), 2)]:
        assert c.lookup(lat, lon).status == 'INVALID_COORDINATES'
    assert not calls


def test_google_returns_country_postal_but_no_fake_city_or_export_permission():
    c, calls = client([google()], network_enabled=True, google_key='SECRET')
    result = c.lookup(.6, 122.9, expected_country='ID')
    assert result.postcode == '96218' and result.country_code == 'ID'
    assert result.city is None and not result.export_allowed
    assert result.attribution == 'Google Maps'


def test_country_mismatch_never_becomes_accepted_postcode():
    c, _ = client([google(country='MA')], network_enabled=True, google_key='SECRET')
    result = c.lookup(.6, 122.9, expected_country='ID')
    assert result.status == 'REVIEW_REQUIRED'


def test_google_failure_falls_back_without_leaking_key():
    c, calls = client([RuntimeError('network URL?key=SECRET'), osm()], network_enabled=True,
                       google_key='SECRET', nominatim_url='https://licensed.example/reverse')
    result = c.lookup(.6, 122.9)
    assert len(calls) == 2 and result.provider == 'OSM'
    assert 'SECRET' not in str(result.to_dict())
    assert result.export_allowed


def test_public_nominatim_requires_explicit_policy_user_agent_and_persistent_cache(tmp_path):
    c, calls = client([], network_enabled=True, nominatim_url='https://nominatim.openstreetmap.org/reverse')
    assert c.lookup(1, 2).status == 'POLICY_REQUIRED'
    assert not calls
    c, calls = client([osm()], network_enabled=True, nominatim_url='https://nominatim.openstreetmap.org/reverse',
                       accept_public_policy=True, user_agent='CAD2GIS-test/contact@example.com',
                       cache_path=tmp_path / 'cache.json')
    assert c.lookup(1, 2).postcode == '96218'
    assert c.lookup(1, 2).postcode == '96218'
    assert len(calls) == 1


def test_export_lookup_skips_google_and_osm_importance_is_not_confidence():
    c, calls = client([osm()], network_enabled=True, google_key='SECRET',
                       nominatim_url='https://licensed.example/reverse')
    result = c.lookup(1, 2, for_export=True)
    assert 'licensed.example' in calls[0]
    assert result.confidence != .99
    assert result.city is None and result.locality == 'Hutabohu'


@pytest.mark.parametrize('payload,status', [({'status': 'ZERO_RESULTS', 'results': []}, 'NO_RESULT'),
    (google(postcode=None), 'NO_POSTCODE'), ({'status': 'REQUEST_DENIED', 'error_message': 'SECRET'}, 'ERROR')])
def test_no_result_missing_postcode_and_error_are_distinct(payload, status):
    c, _ = client([payload], network_enabled=True, google_key='SECRET')
    result = c.lookup(1, 2)
    assert result.status == status and 'SECRET' not in str(result.to_dict())


def test_cached_result_keeps_original_retrieval_time():
    from datetime import datetime, timezone
    import time
    c, calls = client([], network_enabled=True, google_key='', nominatim_url='https://licensed.example/reverse')
    original_time = time.time() - 3600
    c.cache['https://licensed.example/reverse|1.0,2.0'] = {'time': original_time, 'payload': osm()}
    result = c.lookup(1, 2)
    assert result.retrieved_at == datetime.fromtimestamp(original_time, timezone.utc).isoformat()
    assert not calls
