from shapely.geometry import box,LineString,mapping
from generic_group_constraints import audit
from copy import deepcopy
import generic_group_constraints as constraints


def test_entry_count_deduplicates_optical_and_rejects_third_gate():
    group=dict(id='G',region=mapping(box(0,0,10,10)),maximum_entries=2,region_basis='DECLARED',unrestricted_openings=[])
    lines=[LineString([(-2,y),(3,y)])for y in (2,5,8)]
    assert audit(lines[:2]*2,[group])['groups'][0]['entry_count']==2
    assert audit(lines,[group])['status']=='FAIL'


def test_confirmed_opening_is_exempt_without_changing_building_geometry():
    group=dict(id='G',region=mapping(box(0,0,10,10)),maximum_entries=1,region_basis='DECLARED',
        unrestricted_openings=[mapping(LineString([(0,7),(0,9)]))])
    assert audit([LineString([(-2,y),(3,y)])for y in (2,8)],[group])['status']=='PASS'


def global_rows():
    return [dict(properties={'CODE':code},geometry=mapping(geometry))for code,geometry in
            [('A',box(0,0,2,10)),('B',box(8,0,10,10)),('C',box(20,0,22,2))]]


def test_cross_pm_district_contract_keeps_full_global_region_members_and_limit():
    rows=global_rows()
    group=dict(id='GLOBAL_COURT',buildings=['A','B'],maximum_entries=2,
               max_physical_entries=3,unrestricted_openings=[mapping(LineString([(0,8.8),(0,9.2)]))])
    before=deepcopy((rows,group))
    actual=constraints.district_group_constraints(rows,[group],{'A'})
    assert len(actual)==1
    assert actual[0]['id']=='GLOBAL_COURT'
    assert actual[0]['buildings']==['A','B']
    assert actual[0]['maximum_entries']==2
    assert actual[0]['max_physical_entries']==3
    assert actual[0]['unrestricted_openings']==group['unrestricted_openings']
    from shapely.geometry import shape
    assert shape(actual[0]['region']).equals(box(0,0,10,10))
    assert (rows,group)==before
    actual[0]['buildings'].append('mutated_output')
    assert group==before[1]


def test_each_pm_gets_same_global_contract_and_union_does_not_multiply_quota():
    rows=global_rows();groups=[dict(id='GLOBAL',buildings=['A','B'],maximum_entries=2)]
    pm1=constraints.district_group_constraints(rows,groups,{'A'})
    pm2=constraints.district_group_constraints(rows,groups,{'B'})
    assert pm1==pm2
    left=[LineString([(-2,y),(5,y)])for y in (2,5)]
    right=[LineString([(12,8),(5,8)])]
    assert audit(left,pm1)['status']=='PASS'
    assert audit(right,pm2)['status']=='PASS'
    all_project=audit(left+right,constraints.contract(rows,groups))
    assert all_project['status']=='FAIL'
    assert all_project['groups'][0]['entry_count']==3
    assert all_project['groups'][0]['maximum_entries']==2


def test_unrelated_groups_are_filtered_and_cross_groups_are_not_local_strategies():
    groups=[dict(id='CROSS',buildings=['A','B']),dict(id='LOCAL',buildings=['A']),
            dict(id='OTHER',buildings=['C'])]
    before=deepcopy(groups)
    district=constraints.district_group_constraints(global_rows(),groups,{'A'})
    assert [group['id']for group in district]==['CROSS','LOCAL']
    local=constraints.local_strategy_groups(groups,{'A'})
    assert local==[dict(id='LOCAL',buildings=['A'])]
    assert constraints.local_strategy_groups(groups,{'A','B'})==groups[:2]
    local[0]['buildings'].append('mutated_output')
    assert groups==before


def test_legacy_max_physical_entries_does_not_replace_user_default_two():
    group=dict(id='OLD_PLAN_GROUP',buildings=['A','B'],max_physical_entries=3)
    actual=constraints.district_group_constraints(global_rows(),[group],{'A'})
    assert actual[0]['maximum_entries']==2
    assert actual[0]['max_physical_entries']==3


def test_visible_openings_are_generic_counting_only_and_use_full_project_region():
    from shapely.geometry import shape
    rows=global_rows()[:2]
    public=box(-5,-5,15,15).difference(box(0,0,2,10).union(box(8,0,10,10)))
    groups=[dict(id='G',buildings=['A','B'],maximum_entries=2,entry_count_scope='SHARED_NONOPENING')]
    before=deepcopy((rows,groups));public_before=public.wkb_hex
    derived=constraints.derive_visible_openings(rows,groups,public)
    assert len(derived[0]['unrestricted_openings'])==2
    parts=[shape(geometry)for geometry in derived[0]['unrestricted_openings']]
    assert all(part.geom_type=='LineString'and part.length>0 and part.is_simple for part in parts)
    assert sum(part.length for part in parts)==__import__('pytest').approx(11.992)
    assert derived[0]['unrestricted_openings_basis']=='DERIVED_COUNTING_EXEMPTION_ON_ALREADY_ADMITTED_PUBLIC_GROUND'
    proof=derived[0]['unrestricted_openings_derivation']
    assert proof['counting_inset_m']==.002
    assert proof['physical_ground_unchanged'] is True
    assert len(proof['public_ground_geometry_sha256'])==64
    assert public.wkb_hex==public_before
    assert (rows,groups)==before
    derived[0]['buildings'].append('output_mutation')
    assert groups==before[1]


def test_source_shared_seam_on_building_face_is_not_an_unrestricted_opening():
    from shapely.geometry import shape
    rows=[dict(properties={'CODE':code},geometry=mapping(geometry))for code,geometry in
          [('A',box(0,0,5,10)),('B',box(5,0,10,10))]]
    public=box(-2,-2,12,12).difference(box(0,0,10,10))
    group=dict(id='G',buildings=['A','B'],maximum_entries=2,entry_count_scope='SHARED_NONOPENING')
    result=constraints.derive_visible_openings(rows,[group],public)
    assert result[0]['unrestricted_openings']==[]
    frozen=constraints.contract(rows,result)
    assert audit([LineString([(5,-1),(5,5)])],frozen)['groups'][0]['entry_count']==1


def test_point_only_boundary_contact_never_becomes_opening():
    from shapely.geometry import Polygon
    public=box(-1,-1,1,1)
    x,y=public.buffer(-.002).bounds[2:]
    triangle=Polygon([(x,y),(x+2,y),(x,y+2)])
    rows=[dict(properties={'CODE':'A'},geometry=mapping(triangle))]
    group=dict(id='POINT_TOUCH',buildings=['A'],entry_count_scope='SHARED_NONOPENING')
    assert constraints.derive_visible_openings(rows,[group],public)[0]['unrestricted_openings']==[]


def test_other_count_scopes_and_explicit_opening_contracts_remain_untouched():
    groups=[dict(id='ALL',buildings=['A'],maximum_entries=3,entry_count_scope='ALL_ENTRIES'),
            dict(id='EXPLICIT',buildings=['B'],unrestricted_openings=[mapping(LineString([(0,0),(1,0)]))])]
    before=deepcopy(groups)
    result=constraints.derive_visible_openings(global_rows(),groups,None)
    assert result==before
    result[0]['buildings'].append('not_original')
    assert groups==before


def test_selected_scope_does_not_inherit_legacy_three_entry_cap():
    group=dict(id='G',buildings=['A','B'],max_physical_entries=3,entry_count_scope='SHARED_NONOPENING')
    result=constraints.derive_visible_openings(global_rows(),[group],box(-5,-5,25,15))
    assert result[0]['maximum_entries']==2
    assert result[0]['max_physical_entries']==3


def test_selected_visible_opening_contract_rejects_unsafe_counting_inset():
    import pytest
    group=dict(id='G',buildings=['A'],entry_count_scope='SHARED_NONOPENING')
    with pytest.raises(ValueError,match='VISIBLE_OPENING_COUNTING_INSET'):
        constraints.derive_visible_openings(global_rows(),[group],box(-5,-5,25,15),counting_inset_m=.001)


def test_selected_scope_rejects_explicit_three_rather_than_silently_relaxing_two():
    import pytest
    group=dict(id='G',buildings=['A'],maximum_entries=3,entry_count_scope='SHARED_NONOPENING')
    with pytest.raises(ValueError,match='VISIBLE_OPENING_SHARED_NONOPENING_MAXIMUM_TWO'):
        constraints.derive_visible_openings(global_rows(),[group],box(-5,-5,25,15))


def test_selected_scope_invalid_geometry_has_stable_diagnostic():
    import pytest
    group=dict(id='G',buildings=['A'],entry_count_scope='SHARED_NONOPENING')
    with pytest.raises(ValueError,match='VISIBLE_OPENING_PUBLIC_POLYGON_REQUIRED'):
        constraints.derive_visible_openings(global_rows(),[group],{'type':'InventedGeometry','coordinates':[]})
