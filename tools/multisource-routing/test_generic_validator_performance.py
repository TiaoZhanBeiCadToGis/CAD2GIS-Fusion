"""Static geometry preparation stays constant as candidate rows increase."""
from copy import deepcopy
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union
from test_generic_well_constraints import scenario, validator


def repeated_rows(package,count=24):
    package=deepcopy(package)
    for layer in ('CABLE','INFRASTRUCTURE'):
        original=package['layers'][layer][0]
        for number in range(count):
            row=deepcopy(original);row['properties']['CODE']+='-'+str(number)
            package['layers'][layer].append(row)
    return package


def test_admitted_ground_buffer_is_prepared_once_for_repeated_checks(monkeypatch):
    package,record,ground,entry=scenario();package=repeated_rows(package)
    expected=ground.union(unary_union([entry]));calls=[];original=BaseGeometry.buffer
    def counted(geometry,distance,*args,**kwargs):
        if distance==.001 and geometry.equals(expected):calls.append(1)
        return original(geometry,distance,*args,**kwargs)
    monkeypatch.setattr(BaseGeometry,'buffer',counted)
    check=validator(package,record,ground,entry)
    for _ in range(2):assert check(deepcopy(package))['status']=='PASS'
    assert len(calls)==1,'Static admitted ground was buffered again for each row/check'


def test_building_identity_interior_is_prepared_once_without_widening(monkeypatch):
    from shapely.geometry import shape
    package,record,ground,entry=scenario();package=repeated_rows(package)
    roof=shape(record['layers']['buildings'][0]['geometry']);calls=[];original=BaseGeometry.buffer
    def counted(geometry,distance,*args,**kwargs):
        if distance==-1e-7 and geometry.equals(roof):calls.append(kwargs.get('join_style'))
        return original(geometry,distance,*args,**kwargs)
    monkeypatch.setattr(BaseGeometry,'buffer',counted)
    check=validator(package,record,ground,entry)
    for _ in range(2):assert check(deepcopy(package))['status']=='PASS'
    assert calls==[2],'Exact building identity buffer should be reused without a wider tolerance'
