"""Route-local geometry preparation must preserve exact legacy support decisions."""
from copy import deepcopy

import pytest
from shapely.geometry import LineString,Point,mapping

from test_design_metric_context import engine


def route_case(repeats=4):
    points={key:dict(geometry=mapping(Point(x,y)))for key,x,y in [('a',0.,0.),('b',10.,0.),('unused',30.,40.)]}
    package=dict(crs='EPSG:32629',layers=dict(
        SITE=[dict(properties=dict(CODE='PM'),geometry=mapping(Point(0,0)))],
        BOITE=[dict(properties=dict(CODE='PBO'),geometry=mapping(Point(10,0)))],
        CABLE=[dict(properties=dict(CODE='C'+str(i),ORIGINE='PM',EXTREMITE='PBO',CAPACITE=12,LONGUEUR=10.),
                    geometry=mapping(LineString([(0,0),(10,0)])))for i in range(repeats)]),
        relationships=dict(model_codes=[dict(layer='INFRASTRUCTURE',code='INF',model_id='link')],
            cable_infrastructure=[dict(cable_code='C'+str(i),infrastructure_code='INF',order=0)for i in range(repeats)]))
    return package,dict(metric_crs='EPSG:32629',points=points)


def test_each_current_support_geometry_is_parsed_once_per_route_reconstruction(engine,monkeypatch):
    module=engine('shared_well_optimization');package,physical=route_case()
    point_ids={id(row['geometry'])for row in physical['points'].values()}
    original=module.shape;seen=[]
    def counted(value):
        if id(value)in point_ids:seen.append(id(value))
        return original(value)
    monkeypatch.setattr(module,'shape',counted)
    assert len(module._routes(package,physical))==4
    assert len(seen)==len(physical['points'])
    assert set(seen)==point_ids


@pytest.mark.parametrize('reverse',[False,True])
def test_prepared_routes_equal_global_legacy_support_and_do_not_mutate_inputs(engine,reverse):
    module=engine('shared_well_optimization');package,physical=route_case()
    if reverse:physical['points']=dict(reversed(list(physical['points'].items())))
    saved=deepcopy((package,physical))
    start=module._support(Point(0,0),physical['points']);end=module._support(Point(10,0),physical['points'])
    assert module._routes(package,physical)=={'C'+str(i):dict(keys=['link'],start=start,end=end,capacity=12,old_length=10.)for i in range(4)}
    assert (package,physical)==saved


@pytest.mark.parametrize('supports',[
    {},
    {'distant':(1.,0.)},
    {'a':(-.00001,0.),'b':(.00001,0.)},
    {'a':(0.,0.),'near':(.000000005,0.)},
])
def test_bad_and_tied_supports_raise_the_identical_legacy_error(engine,supports):
    module=engine('shared_well_optimization');package,physical=route_case()
    physical['points']={key:dict(geometry=mapping(Point(xy)))for key,xy in supports.items()}
    with pytest.raises(ValueError,match='^SHARED_WELL_DEVICE_SUPPORT$')as old:module._support(Point(0,0),physical['points'])
    with pytest.raises(type(old.value),match='^'+str(old.value)+'$'):module._routes(package,physical)


def test_route_preparation_is_recreated_when_current_support_geometry_changes(engine):
    module=engine('shared_well_optimization');package,physical=route_case()
    assert module._routes(package,physical)['C0']['start']=='a'
    physical['points']['a']['geometry']=mapping(Point(1,0))
    with pytest.raises(ValueError,match='SHARED_WELL_DEVICE_SUPPORT'):module._routes(package,physical)


def test_no_endpoint_search_keeps_legacy_empty_route_behavior(engine):
    module=engine('shared_well_optimization');package,physical=route_case(0)
    physical['points']={'unused':dict(geometry={'type':'INVALID_UNUSED_POINT'})}
    assert module._routes(package,physical)=={}
