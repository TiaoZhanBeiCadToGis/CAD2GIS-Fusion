from copy import deepcopy

from shapely.geometry import Point, LineString

from cad2gis.field_evidence import evidence_for
from fusion_test_helpers import feature


def enrich(features, config=None):
    from cad2gis import boite_field_enrichment
    return boite_field_enrichment.enrich_boite_fields(features, config)


def box(**props):
    return feature('BOITE', 'B', Point(1, 0), {'CODE': 'B1', 'TYPE': 'FAT', **props})


def cable(handle='C', **props):
    return feature('CABLE', handle, LineString([(0, 0), (1, 0)]),
                   {'CODE': 'C1', 'EXTREMITE': 'B1', 'REF_PM': 'PM1', **props})


def home(handle='H1', **props):
    return feature('IMB', handle, Point(1, 1), {
        'SOURCE_HANDLE': handle, 'SOURCE_PREMISE_LABEL': '1',
        'PREMISE_GEOMETRY_EVIDENCE': 'SOURCE_HOME_NUMBER_TEXT_ANCHOR',
        'HOMEPASS_AREA_EVIDENCE': 'SOURCE_POINT_UNIQUE_AREA',
        'SERVICE_RELATION_STATUS': 'UNIQUE_CANDIDATE',
        'SERVICE_BOITE_SOURCE_HANDLE': 'B', 'BPE_CODE': 'B1',
        'BPE_CODE_STATUS': 'CONFIRMED_SERVICE_RELATION', **props})


CONFIG = {'household_counting': True, 'reserve_fibres': 0,
          'default_splices': 0, 'decision_source': 'REVIEW_TEST'}


def test_existing_matching_relation_gets_validation_evidence_without_becoming_owned():
    b, c = box(CABLE_AMONT='C1'), cable()
    enrich([b, c])
    ev = evidence_for(b, 'CABLE_AMONT')
    assert ev and ev.value == 'C1' and not ev.rule_id.startswith('FINAL_BOITE_')
    enrich([b])
    assert b.fixed_props['CABLE_AMONT'] == 'C1'


def test_final_incoming_code_ignores_stale_handle_and_is_idempotent():
    b, c = box(CONNECTED_CABLE='old-handle'), cable(TYPE_CABLE='DISTRIBUTION')
    before = deepcopy(c.fixed_props)
    enrich([b, c])
    assert b.fixed_props['CABLE_AMONT'] == 'C1'
    assert b.fixed_props['REF_PM'] == 'PM1'
    assert b.fixed_props['TYPE_STRUCTURE'] == 'DISTRIBUTION'
    assert c.fixed_props == before
    snapshot = deepcopy(b.fixed_props)
    enrich([b, c])
    assert b.fixed_props == snapshot


def test_multiple_incoming_and_duplicate_codes_are_unresolved():
    for cables in ([cable(), cable('D', CODE='C2')],
                   [cable(), cable('D', EXTREMITE='B2')]):
        b = box()
        report = enrich([b, *cables])
        assert not b.fixed_props.get('CABLE_AMONT')
        assert report['unresolved']
    b = box()
    enrich([b, box(), cable()])
    assert not b.fixed_props.get('CABLE_AMONT')


def test_existing_values_and_manual_edit_survive_recomputation():
    b = box(CABLE_AMONT='manual', REF_PM='manual-root')
    enrich([b, cable()])
    assert b.fixed_props['CABLE_AMONT'] == 'manual'
    assert b.fixed_props['REF_PM'] == 'manual-root'
    b = box()
    enrich([b, cable()])
    b.fixed_props['CABLE_AMONT'] = 'edited'
    enrich([b, cable(CODE='C2')])
    assert b.fixed_props['CABLE_AMONT'] == 'edited'
    assert evidence_for(b, 'CABLE_AMONT') is None


def test_generated_values_clear_when_topology_changes():
    b, c = box(), cable(TYPE_CABLE='DISTRIBUTION')
    enrich([b, c])
    c.fixed_props['EXTREMITE'] = 'OTHER'
    enrich([b, c])
    assert not b.fixed_props.get('CABLE_AMONT')
    assert not b.fixed_props.get('REF_PM')
    assert not b.fixed_props.get('TYPE_STRUCTURE')
    assert evidence_for(b, 'CABLE_AMONT') is None


def test_only_distinct_validated_numeric_households_count_and_defaults_are_scoped():
    b = box()
    rows = [b, home(), home(), home('H2', SOURCE_PREMISE_LABEL='2')]
    enrich(rows)
    assert not b.fixed_props.get('NB_LOGEMENT')
    enrich(rows, CONFIG)
    assert b.fixed_props['NB_LOGEMENT'] == 2
    assert b.fixed_props['NB_FIBRE_UTIL'] == 2
    assert b.fixed_props['NB_SPLICES'] == 0
    assert evidence_for(b, 'NB_SPLICES').evidence_level == 'PROFILE_DEFAULT'
    assert evidence_for(b, 'NB_FIBRE_UTIL').evidence_level == 'PROFILE_DEFAULT'
    enrich([b], CONFIG)
    assert not b.fixed_props.get('NB_LOGEMENT')
    assert b.fixed_props['NB_SPLICES'] == 0


def test_school_or_unknown_makes_household_total_incomplete():
    for unknown in (home('school', SOURCE_PREMISE_LABEL='School'),
                    home('unknown', PREMISE_GEOMETRY_EVIDENCE='BUILDING_BOUNDARY')):
        b = box()
        report = enrich([b, home(), unknown], CONFIG)
        assert not b.fixed_props.get('NB_LOGEMENT')
        assert not b.fixed_props.get('NB_FIBRE_UTIL')
        assert b.fixed_props['NB_SPLICES'] == 0
        assert any(r.get('known_numeric_households') == 1 for r in report['unresolved'])


def test_approved_named_public_service_counts_fibre_but_not_household():
    b = box()
    config = {
        **CONFIG,
        'named_service_patterns': [r'^(?:SDN|SMPN)\b'],
        'count_named_services_for_fibre': True,
    }
    report = enrich([
        b,
        home('H1', SOURCE_PREMISE_LABEL='101'),
        home('school', SOURCE_PREMISE_LABEL='SDN 10 LIMBOTO BARAT'),
    ], config)
    assert b.fixed_props['NB_LOGEMENT'] == 1
    assert b.fixed_props['NB_FIBRE_UTIL'] == 2
    assert not any(row.get('field') == 'NB_LOGEMENT' for row in report['unresolved'])


def test_earlier_topology_fill_preserves_manual_upstream_reference():
    from cad2gis.project_profile import _fill_topology
    b = box(CABLE_AMONT='manual')
    _fill_topology([b, cable()], [])
    assert b.fixed_props['CABLE_AMONT'] == 'manual'


def test_conflicting_duplicate_household_handle_and_pending_links_do_not_count():
    b = box()
    enrich([b, home(), home(BPE_CODE='B2'),
            home('H2', SERVICE_RELATION_STATUS='PENDING_REVIEW')], CONFIG)
    assert not b.fixed_props.get('NB_LOGEMENT')


def test_existing_household_counts_are_not_replaced():
    b = box(NB_LOGEMENT=19, NB_FIBRE_UTIL=8, NB_SPLICES=9)
    enrich([b, home()], CONFIG)
    assert (b.fixed_props['NB_LOGEMENT'], b.fixed_props['NB_FIBRE_UTIL'],
            b.fixed_props['NB_SPLICES']) == (19, 8, 9)


def test_missing_field_summary_uses_canonical_fields():
    from cad2gis.project_profile import refresh_field_fill_summary
    b = box(NB_LOGEMENT=2, NB_FIBRE_UTIL=2, TYPE_STRUCTURE='DISTRIBUTION')
    report = refresh_field_fill_summary([b], {})
    missing = report['field_null_summary']['BOITE']['missing']
    assert 'NB_LOGEMENTS' not in missing
    assert 'NB_FIBRES_UTILISEES' not in missing
    assert 'TYPE_STRUC' not in missing


def test_missing_summary_respects_canonical_address_cassette_and_cable_counts():
    from cad2gis.project_profile import refresh_field_fill_summary
    b = box(ADRESSSE='Source address', NB_CASSETTES_MAX=2)
    c = cable(NB_FIBRE_UTIL=0, NB_FIBRE_DISP=48, TYPE_PROP='SOURCE')
    result = refresh_field_fill_summary([b, c], {})['field_null_summary']
    assert 'ADRESSE' not in result['BOITE']['missing']
    assert 'NB_CASSETTES' not in result['BOITE']['missing']
    assert 'NB_FIBRES_UTILISEES' not in result['CABLE']['missing']
    assert 'NB_FIBRES_DISPONIBLES' not in result['CABLE']['missing']


def test_household_defaults_invalidate_when_profile_authorization_removed():
    b = box()
    enrich([b, home()], CONFIG)
    enrich([b, home()])
    assert not b.fixed_props.get('NB_LOGEMENT')
    assert not b.fixed_props.get('NB_FIBRE_UTIL')
    assert 'NB_SPLICES' not in b.fixed_props


def test_changed_pm_and_role_refresh_only_owned_values():
    b, c = box(), cable(TYPE_CABLE='DISTRIBUTION')
    enrich([b, c])
    c.fixed_props.update(REF_PM='PM2', TYPE_CABLE='TRANSPORT')
    enrich([b, c])
    assert b.fixed_props['REF_PM'] == 'PM2'
    assert b.fixed_props['TYPE_STRUCTURE'] == 'TRANSPORT'


def test_existing_reference_validation_expires_without_erasing_source_value():
    b, c = box(CABLE_AMONT='C1'), cable()
    enrich([b, c])
    assert evidence_for(b, 'CABLE_AMONT') is not None
    enrich([b])
    assert b.fixed_props['CABLE_AMONT'] == 'C1'
    assert evidence_for(b, 'CABLE_AMONT') is None


def test_verified_midspan_source_contact_maps_to_final_cable_not_endpoint_only():
    b = box(CABLE_AMONT='C1', CONNECTED_CABLE_HANDLE='C', TOPOLOGY_STATUS='ON_CABLE',
            TOPOLOGY_EVIDENCE='SOURCE_SYMBOL_BOUNDARY_CONTACT')
    c = cable(EXTREMITE='B2', TYPE_CABLE='DISTRIBUTION')
    enrich([b, c])
    assert evidence_for(b, 'CABLE_AMONT') is not None
    assert b.fixed_props['TYPE_STRUCTURE'] == 'DISTRIBUTION'
    b.fixed_props['CONNECTED_CABLE_HANDLE'] = 'STALE'
    enrich([b, c])
    assert evidence_for(b, 'CABLE_AMONT') is None


def test_plain_connected_handle_without_source_contact_is_not_an_incoming_proof():
    b, c = box(CABLE_AMONT='C1', CONNECTED_CABLE_HANDLE='C'), cable(EXTREMITE='B2')
    enrich([b, c])
    assert evidence_for(b, 'CABLE_AMONT') is None
