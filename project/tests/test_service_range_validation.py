from shapely.geometry import Point, LineString, box
from cad2gis.design_checker import DesignChecker
from fusion_test_helpers import feature


def network():
    root = feature('SITE', 'ROOT-H', Point(0,0), {'TYPE':'FDT','CODE':'ROOT'})
    fat = feature('BOITE', 'FAT-H', Point(10,0), {'TYPE':'FAT','CODE':'FAT'})
    cable = feature('CABLE', 'C1', LineString([(0,0),(10,0)]), {'ORIGINE':'ROOT','EXTREMITE':'FAT'})
    return {'SITE':[root],'BOITE':[fat],'CABLE':[cable]}


def source_range(handle, geometry):
    return feature('ZPM', handle, geometry, {'ZONE_GENERATION_RULE':'SOURCE_SERVICE_ZONE_DELIVERY_V1'})


def test_unnamed_untyped_cable_proves_connection_but_does_not_fabricate_role_or_parent():
    rows = network(); rows['ZPM']=[source_range('AREA',box(0,0,20,20))]
    checker=DesignChecker();checker._check_isolation(rows)
    assert not [r for r in checker.items if r.severity=='ERROR']
    assert any(r.rule_id=='5.30' and r.detail['connected_role_unstated'] for r in checker.items)
    assert not rows['BOITE'][0].fixed_props.get('REF_PM')
    assert not rows['CABLE'][0].fixed_props.get('TYPE_CABLE')


def test_actual_disconnection_remains_an_error():
    rows=network();rows['CABLE']=[];rows['ZPM']=[source_range('AREA',box(0,0,20,20))]
    checker=DesignChecker();checker._check_isolation(rows)
    assert {'5.20','5.30','5.40'} <= {r.rule_id for r in checker.items if r.severity=='ERROR'}


def test_multiple_reachable_roots_do_not_assert_unique_service_parent():
    rows=network()
    rows['SITE'].append(feature('SITE','R2',Point(20,0),{'TYPE':'FDT','CODE':'ROOT2'}))
    rows['CABLE'].append(feature('CABLE','C2',LineString([(20,0),(10,0)]),{'ORIGINE':'ROOT2','EXTREMITE':'FAT'}))
    checker=DesignChecker();checker._check_isolation(rows)
    assert len([r for r in checker.items if r.rule_id=='5.20' and r.severity=='ERROR'])==2


def test_formal_pm_zones_still_require_matching_root_identity():
    rows=network();rows['ZPM']=[feature('ZPM','FORMAL',box(0,0,20,20),{'CODE':'OTHER'})]
    checker=DesignChecker();checker._check_isolation(rows)
    assert any(r.rule_id=='5.10' and r.severity=='ERROR' for r in checker.items)


def test_source_service_overlap_is_visible_without_claiming_disjoint_pm_partitions():
    rows={'ZPM':[source_range('A',box(0,0,10,10)),source_range('B',box(5,0,15,10))]}
    checker=DesignChecker();checker._check_geometry(rows)
    overlap=next(r for r in checker.items if r.rule_id=='6.10')
    assert overlap.severity=='WARNING' and overlap.detail['overlap_area_native_sq']==50
    for item in rows['ZPM']:item.fixed_props.clear()
    checker=DesignChecker();checker._check_geometry(rows)
    assert next(r for r in checker.items if r.rule_id=='6.10').severity=='ERROR'
