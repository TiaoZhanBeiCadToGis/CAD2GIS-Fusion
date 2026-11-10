"""Regression: a rounded proposed junction can co-locate with a fixed PBO."""
from copy import deepcopy
import importlib
import pytest
from shapely.geometry import Point,LineString,mapping,shape

def module():
    return importlib.import_module('engine_overrides.full_service_geometry')

def package(offset=.000035):
    def row(code,geometry,**props):return dict(geometry=mapping(geometry),properties=dict(CODE=code,**props))
    return dict(crs='EPSG:32629',layers=dict(
        PTECH=[row('UNF-CHA-0001',Point(0,0)),row('UNF-IMM-0002',Point(10,0)),row('UNF-CHA-0003',Point(10+offset,0))],
        SITE=[row('PM',Point(0,0))],BOITE=[row('BPE',Point(10+offset,0),CODE_PTC='UNF-CHA-0003')],
        INFRASTRUCTURE=[row('UNF-INF-0001',LineString([(0,0),(10,0)]),TYPE='SOUTERRAIN',ORIGINE='UNF-CHA-0001',EXTREMITE='UNF-IMM-0002'),
                        row('UNF-INF-0002',LineString([(0,0),(10+offset,0)]),TYPE='SOUTERRAIN',ORIGINE='UNF-CHA-0001',EXTREMITE='UNF-CHA-0003')],
        CABLE=[row('CABLE',LineString([(0,0),(10+offset,0)]),MODE_POSE='SOUTERRAIN',ORIGINE='PM',EXTREMITE='BPE')]),
        association_expectations=dict(cable_paths={'CABLE':['UNF-INF-0002']}))

def test_numerical_junction_alias_preserves_fixed_equipment_and_existing_corridor():
    p=package();before=deepcopy(p['layers']['BOITE']);audit=module().node_underground(p)
    assert p['layers']['BOITE']==before
    assert audit['numerical_endpoint_aliases'] and max(r['distance_m'] for r in audit['numerical_endpoint_aliases'])<=.0001
    assert shape(p['layers']['CABLE'][0]['geometry']).length<=10.000035+.001

def test_centimetre_gap_is_not_treated_as_numerical_alias():
    # There is no carrier to the actual device; no geometry may be invented.
    p=package(.01);p['layers']['INFRASTRUCTURE']=p['layers']['INFRASTRUCTURE'][:1]
    # Keep a valid existing-carrier reference so this exercises endpoint
    # geometry, rather than a missing-foreign-key fixture rejected upstream.
    p['association_expectations']['cable_paths']['CABLE']=['UNF-INF-0001']
    with pytest.raises(ValueError,match='UNDERGROUND_ENDPOINT_NOT_ON_CARRIER'):
        module().node_underground(p)
