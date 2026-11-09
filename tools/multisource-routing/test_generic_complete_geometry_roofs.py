from copy import deepcopy
from types import SimpleNamespace
import pytest
from shapely.geometry import box,mapping
import generic_project_replay as replay
from generic_project_import import DEFAULT_PRICES
from test_design_metric_context import engine
from test_generic_upstream_package import baseline,route


def test_global_geometry_uses_all_frozen_building_and_static_faces_without_mutating_child_raw():
    raw={'access_evidence':{'__surface__':{'roofs':[mapping(box(0,0,1,1))],'pavement':None}},'unrelated':'UNCHANGED'}
    record={'crs':'EPSG:32629','layers':{'buildings':[{'geometry':mapping(box(0,0,1,1))},{'geometry':mapping(box(2,0,3,1))}],
        'obstacles_static':[{'geometry':mapping(box(4,0,5,1))}]}}
    before=deepcopy((raw,record));fn=getattr(replay,'complete_geometry_raw',None)
    assert callable(fn),'Global geometry must not use only the first district roofs'
    complete=fn(raw,record,metric_crs='EPSG:32629')
    assert complete['access_evidence']['__surface__']['roofs']==[row['geometry']for role in ('buildings','obstacles_static')for row in record['layers'][role]]
    assert complete['unrelated']=='UNCHANGED'and(raw,record)==before
    assert complete['complete_geometry_roofs']['building_count']==2
    assert complete['complete_geometry_roofs']['static_count']==1
    with pytest.raises(ValueError,match='GEOMETRY_ROOF_CRS'):
        fn(raw,record,metric_crs='EPSG:32748')


def test_upstream_physical_normalization_receives_the_explicit_complete_roofs(engine):
    import generic_upstream_package
    engine('design_metric_context').set_metric_crs('EPSG:32748')
    package,profile=baseline(engine);roofs=[mapping(box(500100,9000100,500101,9000101))];calls=[]
    original=engine('full_service_geometry').node_underground
    def normalized(value,**kwargs):
        calls.append(deepcopy(kwargs.get('building_roofs')))
        return original(value,**kwargs)
    def guarded_module(name):
        return SimpleNamespace(node_underground=normalized)if name=='full_service_geometry'else engine(name)
    generic_upstream_package.build_upstream_package(package,route(),DEFAULT_PRICES,profile=profile,
        engine=guarded_module,building_roofs=roofs)
    assert calls==[roofs],'The second physical noding pass must not erase an exact legal boundary kink'
