"""Whole replay validates pinned graph input and compares actual formal quotes."""
from copy import deepcopy
from types import SimpleNamespace
import pytest
from shapely.geometry import LineString,mapping,shape
from test_design_metric_context import engine
from test_generic_upstream_package import baseline,route
from generic_project_import import write,sha
from test_generic_portal_routing import case,attach
import generic_project_replay as replay


def test_actual_joined_network_selects_new_core_and_keeps_unused_gate_closed(case):
    admitted=attach(case);gate=admitted['gates'][0]
    package=dict(crs=case['record']['crs'],layers={'INFRASTRUCTURE':[dict(properties={'TYPE':'SOUTERRAIN'},geometry=gate['core_geometry'])]})
    selected=replay.actual_upstream_portal_policy(package,case['policy'],[],package['crs'])
    assert selected['_selected_project_portal_ids']==[gate['id']]
    assert selected['public_allowed'].covers(shape(gate['core_geometry']))
    package['layers']['INFRASTRUCTURE']=[]
    unused=replay.actual_upstream_portal_policy(package,case['policy'],[],package['crs'])
    assert unused['_project_portal_gates']==[]
    assert not unused['public_allowed'].covers(shape(gate['core_geometry']))


def test_upstream_request_hash_is_checked_before_runtime_rebinding(tmp_path):
    function=getattr(replay,'read_upstream_request',None)
    assert callable(function),'pinned upstream request loader missing'
    import eja_solver
    for name in (*eja_solver.FIXED_INPUTS,'design-surfaces'):write(tmp_path/'fixed'/(name+'.json'),{})
    value=dict(engine_root='old',immutable_source_pin='same',input_directory=str(tmp_path/'fixed'),output_directory=str(tmp_path/'solve'))
    write(tmp_path/'solve/graph/input-pins.json',eja_solver.input_pins(value))
    path=tmp_path/'probe.json';write(path,value)
    request=dict(upstream_request_path=str(path),upstream_request_sha256=sha(path),runtime_root='current')
    result=function(request);assert result['engine_root']=='current'and result['immutable_source_pin']=='same'
    write(path,dict(engine_root='changed'))
    with pytest.raises(ValueError,match='UPSTREAM_REQUEST_CHANGED'):function(request)


def test_formal_selector_uses_complete_known_cost_or_price_free_length(engine):
    function=getattr(replay,'select_formal_upstream',None)
    assert callable(function),'complete formal upstream selector missing'
    engine('design_metric_context').set_metric_crs('EPSG:32748')
    package,profile=baseline(engine)
    direct=route();direct['candidate_id']='A'
    detour=deepcopy(direct);detour['candidate_id']='B'
    detour['pm_paths']['PM']['geometry']=mapping(LineString([(499990,9000000),(499990,9000005),(500000,9000005),(500000,9000000)]))
    detour['physical_segments']=[dict(id='UP',geometry=deepcopy(detour['pm_paths']['PM']['geometry']),owners=['PM'],mode='SOUTERRAIN')]
    from generic_project_import import DEFAULT_PRICES
    def actual_validator(value,candidate):
        assert engine('full_service_candidates').verify_and_quote(value)['status']=='PASS'
        return value,dict(status='PASS',synthetic_explicit_public_fixture=True)
    family=dict(status='PASS',candidates=[detour,direct],audit={'global_optimum_claimed':False},rejected=[])
    out,audit=function(package,family,DEFAULT_PRICES,profile=profile,solver=SimpleNamespace(module=engine),mode='LENGTH',
        finalize_package=None,candidate_validator=actual_validator,building_roofs=[])
    assert out['planned_upstream_contract']['route_candidate_id']=='A'
    assert len(audit['candidate_trials'])==2 and all(row['status']=='PASS'for row in audit['candidate_trials'])
    assert audit['selection_basis']=='COMPLETE_PRICE_FREE_CABLE_PLUS_UNION_INFRA_LENGTH'
