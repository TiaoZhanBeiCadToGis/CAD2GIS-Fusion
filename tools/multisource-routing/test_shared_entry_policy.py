import importlib.util
from pathlib import Path
from copy import deepcopy
import pytest
from shapely.geometry import box,LineString,Point,mapping


def backend():
    p=Path(__file__).with_name('shared_entry_policy.py');assert p.exists(),'shared entry policy helper missing'
    spec=importlib.util.spec_from_file_location('shared_entry_policy_tested',p);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m


def record(enabled=False):
    return dict(project_id='EJA02',routing_policy=dict(allow_shared_boundary_entry=enabled),layers=dict(buildings=[dict(geometry=mapping(box(0,0,2,4)),properties={'CODE':'A'}),dict(geometry=mapping(box(2,0,4,4)),properties={'CODE':'B'})],shared_boundary_corridors=[dict(geometry=mapping(LineString([(2,0),(2,4)])),properties={'CODE':'old-core'})]))


def test_project_defaults_and_explicit_boolean_options_and_frozen_request_mismatch():
    m=backend();assert m.shared_entry_enabled({},project_id='Plan') is True
    assert m.shared_entry_enabled({},project_id='EJA02') is False
    assert m.shared_entry_enabled({'config':{'allow_shared_boundary_entry':True}},project_id='EJA02') is True
    assert m.shared_entry_enabled({'routing_policy':{'allow_shared_boundary_entry':False}},project_id='Plan') is False
    with pytest.raises(ValueError,match='FROZEN'):m.validate_frozen_shared_entry_option({'allow_shared_boundary_entry':True},record(False),project_id='EJA02')
    assert m.validate_frozen_shared_entry_option({},record(False),project_id='EJA02') is False
    with pytest.raises(ValueError):m.shared_entry_enabled({'allow_shared_boundary_entry':'false'})


def test_cached_actual_common_wall_guard_forbids_linear_use_but_allows_point_touch_and_private():
    m=backend();r=record(False);c=m.shared_entry_constraints(r)
    assert not m.public_shared_entry_allowed(LineString([(2,-1),(2,5)]),c)
    assert m.public_shared_entry_allowed(LineString([(0,0),(2,0)]),c)
    assert m.public_shared_entry_allowed(LineString([(1,1),(3,1)]),c)  # point crossing is a building-interior guard's responsibility
    assert m.shared_entry_constraints(deepcopy(r))['shared_lines'] is c['shared_lines']
    r['routing_policy']['allow_shared_boundary_entry']=True
    assert m.public_shared_entry_allowed(LineString([(2,0),(2,4)]),m.shared_entry_constraints(r))


def test_disabled_active_cores_are_archived_not_admitted_and_buildings_never_mutate():
    m=backend();r=record(False);before=deepcopy(r);out=m.apply_shared_entry_policy(r)
    assert out['layers']['shared_boundary_corridors']==[]
    assert out['shared_entry_policy']['disabled_source_core_count']==1
    assert out['layers']['buildings']==before['layers']['buildings'] and r==before


def test_other_actual_roof_faces_are_not_an_exemption_from_disabled_entry():
    m=backend();r=record(False);r['layers']['obstacles_static']=[r['layers']['buildings'].pop()]
    assert not m.public_shared_entry_allowed(LineString([(2,0),(2,4)]),m.shared_entry_constraints(r))
