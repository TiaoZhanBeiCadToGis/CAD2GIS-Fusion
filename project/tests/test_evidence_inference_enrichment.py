import json

from shapely.geometry import LineString, Point, Polygon

from cad2gis.field_evidence import evidence_for
from fusion_test_helpers import feature


CONFIG = {
    'decision_source': 'USER_REVIEW_20260905',
    'address_hierarchy': {
        'order': ['COMMUNE', 'VILLE', 'PROVINCE', 'REGION'],
    },
    'cable': {'planned_type_prop': 'CONSTRUCTION'},
    'ptech': {
        'pole_nature_default': 'AUTRE',
        'pole_type_appui_default': 'S',
        'planned_height_pattern': r'\bNEW\s+POLE\s+(\d+(?:\.\d+)?)\b',
    },
    'site': {
        'manufacturer_default': 'FiberHome',
        'fdt_product_template': 'FDT {capacity}F',
        'colocated_support_mode': 'AERIEN',
        'colocation_tolerance': 0.0,
    },
    'boite': {'product_template': '{type} {capacity}F'},
    'homepass': {
        'numeric_pattern': r'^\d+$',
        'public_patterns': [r'^(?:SDN|SMPN)\b'],
        'residential': {
            'TYPE_CLIENT': 'RESIDENTIEL', 'TYPE_BATIMENT': 'BATIMENT',
            'NB_LOC_RES': 1, 'NB_LOC_PRO': 0, 'NB_LOC_TOT': 1,
        },
        'public': {
            'TYPE_CLIENT': 'ADMINISTRATION', 'TYPE_BATIMENT': 'BATIMENT PUBLIC',
            'NB_LOC_RES': 0, 'NB_LOC_PRO': 1, 'NB_LOC_TOT': 1,
        },
        'infer_aerial_from_upstream': True,
    },
    'zones': {'count_service_points': True, 'count_scope': 'DRAWING_SERVICE_SET'},
}


def enrich(items, extracted=None, config=CONFIG):
    from cad2gis.evidence_inference_enrichment import enrich_evidence_inferred_fields
    return enrich_evidence_inferred_fields(items, config, extracted_address=extracted)


def test_comma_address_hierarchy_fills_only_profile_authorized_fields():
    extracted = {
        'address': 'HUTABOHU, LIMBOTO BARAT, GORONTALO REGENCY, GORONTALO 96218',
        'postcode': '96218', 'source_refs': ['DWG_TEXT:636C'],
    }
    site = feature('SITE', 'S', Point(0, 0), {})
    boite = feature('BOITE', 'B', Point(0, 0), {})
    pole = feature('PTECH', 'P', Point(0, 0), {})
    imb = feature('IMB', 'H', Point(0, 0), {})
    enrich([site, boite, pole, imb], extracted)
    assert site.fixed_props['COMMUNE'] == 'HUTABOHU'
    assert boite.fixed_props['VILLE'] == pole.fixed_props['VILLE'] == 'LIMBOTO BARAT'
    assert (imb.fixed_props['COMMUNE'], imb.fixed_props['VILLE']) == ('HUTABOHU', 'LIMBOTO BARAT')
    assert (imb.fixed_props['PROVINCE'], imb.fixed_props['REGION']) == ('GORONTALO REGENCY', 'GORONTALO')
    assert 'DWG_TEXT:636C' in evidence_for(imb, 'VILLE').source_refs
    assert 'PROFILE_REVIEW:USER_REVIEW_20260905' in evidence_for(imb, 'VILLE').source_refs


def test_planning_and_pole_rules_fill_soft_fields_without_inventing_effort():
    cable = feature('CABLE', 'C', LineString([(0, 0), (1, 0)]), {
        'TYPE_CABLE': 'DISTRIBUTION', 'STATUT': 'EN PROJET',
    })
    new_pole = feature('PTECH', 'P1', Point(0, 0), {
        'TYPE': 'APPUI', 'SOURCE_LAYER': 'NEW POLE 7-2.5', 'STATUT': 'EN PROJET',
    })
    old_pole = feature('PTECH', 'P2', Point(2, 0), {
        'TYPE': 'APPUI', 'SOURCE_LAYER': 'EXISTING POLE', 'STATUT': 'DEPLOYE',
    })
    enrich([cable, new_pole, old_pole])
    assert cable.fixed_props['TYPE_PROP'] == 'CONSTRUCTION'
    assert new_pole.fixed_props['HAUTEUR_APPUI'] == 7
    assert new_pole.fixed_props['NATURE'] == 'AUTRE'
    assert new_pole.fixed_props['TYPE_APPUI'] == 'S'
    assert old_pole.fixed_props['NATURE'] == 'AUTRE'
    assert 'HAUTEUR_APPUI' not in old_pole.fixed_props
    assert 'EFFORT_APPUI' not in new_pole.fixed_props


def test_site_product_and_installation_require_block_and_exact_colocation_evidence():
    site = feature('SITE', 'S1', Point(0, 0), {'TYPE': 'FDT'})
    site.block_attrs_json = json.dumps({'att_FDT': '48'})
    pole = feature('PTECH', 'P1', Point(0, 0), {'TYPE': 'APPUI'})
    far_site = feature('SITE', 'S2', Point(1, 0), {'TYPE': 'FDT'})
    enrich([site, pole, far_site])
    assert site.fixed_props['MODE_POSE'] == 'AERIEN'
    assert site.fixed_props['FABRIQUANT'] == 'FiberHome'
    assert site.fixed_props['REF_PRODUIT'] == 'FDT 48F'
    assert 'MODE_POSE' not in far_site.fixed_props
    assert 'REF_PRODUIT' not in far_site.fixed_props


def test_homepass_classification_upstream_access_and_zone_counts_are_audited():
    boite = feature('BOITE', 'B', Point(0, 0), {
        'CODE': 'B1', 'TYPE': 'FAT', 'CAPACITE': 16, 'MODE_POSE': 'APPUI',
    })
    numeric = feature('IMB', 'H1', Point(1, 1), {
        'SOURCE_PREMISE_LABEL': '590', 'BPE_CODE': 'B1',
        'SERVICE_RELATION_STATUS': 'UNIQUE_CANDIDATE',
    })
    # The source polygon is a project service-area object; a validated
    # homepass may sit just outside its rendered edge.
    school = feature('IMB', 'H2', Point(4, 1), {
        'SOURCE_PREMISE_LABEL': 'SDN 10 LIMBOTO BARAT', 'BPE_CODE': 'B1',
        'SERVICE_RELATION_STATUS': 'UNIQUE_CANDIDATE',
    })
    zpm = feature('ZPM', 'ZP', Polygon([(0, 0), (3, 0), (3, 3), (0, 3)]), {})
    znro = feature('ZNRO', 'ZN', Polygon([(0, 0), (3, 0), (3, 3), (0, 3)]), {})
    enrich([boite, numeric, school, zpm, znro])
    assert boite.fixed_props['REF_BPE'] == 'FAT 16F'
    assert numeric.fixed_props['TYPE_CLIENT'] == 'RESIDENTIEL'
    assert numeric.fixed_props['NB_LOC_TOT'] == 1
    assert school.fixed_props['TYPE_CLIENT'] == 'ADMINISTRATION'
    assert school.fixed_props['NB_LOC_TOT'] == 1
    assert 'NB_LOC_TOTAL' not in numeric.fixed_props
    assert numeric.fixed_props['RACCORDEMENT'] == school.fixed_props['RACCORDEMENT'] == 'AERIEN'
    assert zpm.fixed_props['NB_PRISES'] == 1
    assert znro.fixed_props['NB_PRISES'] == 2
    assert evidence_for(znro, 'NB_PRISES').evidence_level == 'RULE_INFERRED'


def test_zone_identity_uses_reviewed_code_grammar_and_unique_pm_site_relation():
    config = {
        'decision_source': 'USER_REVIEW_20260905',
        'zones': {
            'identity': {
                'plate_code_patterns': [
                    r'^(?P<plate>.+)-TR\d+$',
                    r'^(?P<plate>AGA-ALB)$',
                ],
                'nro_code_template': 'UNF-NRO-{plate_code}',
                'match_pm_site_by_code': True,
            },
        },
    }
    site = feature('SITE', 'S1', Point(1, 1), {
        'CODE': 'AGA-ALB-TR2', 'TYPE': 'PM',
    })
    zpm = feature('ZPM', 'ZP1', Polygon([(0, 0), (2, 0), (2, 2), (0, 2)]), {
        'CODE': 'AGA-ALB-TR2',
    })
    znro = feature('ZNRO', 'ZN1', Polygon([(0, 0), (3, 0), (3, 3), (0, 3)]), {
        'CODE': 'AGA-ALB',
    })

    report = enrich([site, zpm, znro], config=config)

    assert zpm.fixed_props['REF_PLAQUE'] == 'AGA-ALB'
    assert zpm.fixed_props['REF_NRO'] == 'UNF-NRO-AGA-ALB'
    assert zpm.fixed_props['REF_SRO'] == 'AGA-ALB-TR2'
    assert zpm.fixed_props['REF_PM'] == 'AGA-ALB-TR2'
    assert znro.fixed_props['REF_PLAQUE'] == 'AGA-ALB'
    assert znro.fixed_props['REF_NRO'] == 'UNF-NRO-AGA-ALB'
    assert evidence_for(zpm, 'REF_SRO').source_type == 'TOPOLOGY'
    assert 'SITE_CODE:AGA-ALB-TR2' in evidence_for(zpm, 'REF_SRO').source_refs
    assert report['unresolved'] == []


def test_zone_identity_keeps_pm_reference_unresolved_when_site_code_is_not_unique():
    config = {
        'decision_source': 'USER_REVIEW_20260905',
        'zones': {
            'identity': {
                'plate_code_patterns': [r'^(?P<plate>IDN-GOR)$'],
                'nro_code_template': 'NRO-{plate_code}',
                'match_pm_site_by_code': True,
            },
        },
    }
    sites = [
        feature('SITE', 'S1', Point(0, 0), {'CODE': 'FDT-01', 'TYPE': 'FDT'}),
        feature('SITE', 'S2', Point(1, 0), {'CODE': 'FDT-02', 'TYPE': 'FDT'}),
    ]
    zpm = feature('ZPM', 'ZP1', Polygon([(0, 0), (2, 0), (2, 2), (0, 2)]), {
        'CODE': 'IDN-GOR',
    })

    report = enrich([*sites, zpm], config=config)

    assert zpm.fixed_props['REF_PLAQUE'] == 'IDN-GOR'
    assert zpm.fixed_props['REF_NRO'] == 'NRO-IDN-GOR'
    assert 'REF_SRO' not in zpm.fixed_props
    assert 'REF_PM' not in zpm.fixed_props
    assert report['unresolved'] == [{
        'layer': 'ZPM', 'handle': 'ZP1', 'field': 'REF_SRO',
        'reason': 'NO_UNIQUE_PM_SITE_CODE_MATCH', 'zone_code': 'IDN-GOR',
        'matching_site_handles': [],
    }]


def test_zone_identity_preserves_existing_conflict_and_rejects_invalid_template():
    config = {
        'decision_source': 'USER_REVIEW_20260905',
        'zones': {
            'identity': {
                'plate_code': 'AGA-ALB',
                'nro_code_template': 'UNF-NRO-{missing}',
            },
        },
    }
    zpm = feature('ZPM', 'ZP1', Polygon([(0, 0), (2, 0), (2, 2), (0, 2)]), {
        'CODE': 'AGA-ALB-TR2', 'REF_PLAQUE': 'SOURCE-PLAQUE',
    })

    report = enrich([zpm], config=config)

    assert zpm.fixed_props['REF_PLAQUE'] == 'SOURCE-PLAQUE'
    assert 'REF_NRO' not in zpm.fixed_props
    assert report['conflicts'][0]['field'] == 'REF_PLAQUE'
    assert report['unresolved'] == [{
        'layer': 'ZPM', 'handle': 'ZP1', 'field': 'REF_NRO',
        'reason': 'INVALID_NRO_CODE_TEMPLATE',
        'template': 'UNF-NRO-{missing}',
    }]
