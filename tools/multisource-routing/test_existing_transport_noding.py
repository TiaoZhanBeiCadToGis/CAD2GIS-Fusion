"""Observed infrastructure IDs and routes survive shared-carrier replay."""
from copy import deepcopy

import pytest
from pyproj import Transformer
from shapely.geometry import Point, LineString, mapping, shape
from shapely.ops import unary_union,transform

from test_design_metric_context import engine, underground_package, row
from test_generic_project_import import payload,RUNTIME
from generic_project_import import create_project,read
from generic_project_model import prepare_project_model


def observed_transport():
    package=underground_package()
    package['layers']['INFRASTRUCTURE'][0]['properties']['CODE']='ExistingDuct'
    package['layers']['CABLE'][0]['properties'].update(TYPE_CABLE='TRANSPORT',CODE_INFRA='ExistingDuct')
    package['association_expectations']['cable_paths']['CABLE']=['ExistingDuct']
    return package


def test_existing_source_transport_arbitrary_carrier_id_is_preserved_and_mapped(engine):
    geometry=engine('full_service_geometry');context=engine('design_metric_context')
    package=observed_transport()
    source=deepcopy(package['layers']['INFRASTRUCTURE'][0])
    observed_cable=deepcopy(package['layers']['CABLE'][0]['geometry'])
    with context.using_metric_crs('EPSG:32748'):
        audit=geometry.stabilize_underground(package)
    assert package['layers']['CABLE'][0]['geometry']==observed_cable
    mapping_record=package['source_infrastructure_carrier_mapping']['ExistingDuct']
    assert mapping_record['source_geometry']==source['geometry']
    assert mapping_record['source_layer']=='INFRASTRUCTURE'
    assert mapping_record['source_code']=='ExistingDuct'
    assert mapping_record['source_geometry_preserved'] is True
    index={r['properties']['CODE']:r for r in package['layers']['INFRASTRUCTURE']}
    rebuilt=unary_union([shape(index[code]['geometry'])for code in mapping_record['replacement_carrier_codes']])
    assert rebuilt.equals_exact(shape(source['geometry']),1e-10)
    assert audit['source_transport_cable_geometry_preserved'] is True
    assert audit['source_infrastructure_mapping']['ExistingDuct']==mapping_record


def test_source_mapping_survives_second_noding_pass_and_physical_intersection(engine):
    geometry=engine('full_service_geometry');context=engine('design_metric_context')
    package=observed_transport()
    original=deepcopy(package['layers']['INFRASTRUCTURE'][0]['geometry'])
    a,b=(500050.,8999990.),(500050.,9000010.)
    package['layers']['PTECH'] += [row('UNF-CHA-0003',Point(a)),row('UNF-CHA-0004',Point(b))]
    package['layers']['SITE'].append(row('OtherPM',Point(a)))
    package['layers']['BOITE'].append(row('OtherPBO',Point(b),CODE_PTC='UNF-CHA-0004'))
    package['layers']['INFRASTRUCTURE'].append(row('OtherExistingDuct',LineString([a,b]),
        TYPE='SOUTERRAIN',ORIGINE='UNF-CHA-0003',EXTREMITE='UNF-CHA-0004'))
    package['layers']['CABLE'].append(row('OtherCable',LineString([a,b]),TYPE_CABLE='TRANSPORT',
        MODE_POSE='SOUTERRAIN',ORIGINE='OtherPM',EXTREMITE='OtherPBO',CODE_INFRA='OtherExistingDuct'))
    package['association_expectations']['cable_paths']['OtherCable']=['OtherExistingDuct']
    with context.using_metric_crs('EPSG:32748'):
        geometry.stabilize_underground(package)
        first=deepcopy(package['source_infrastructure_carrier_mapping'])
        geometry.stabilize_underground(package)
    assert set(package['source_infrastructure_carrier_mapping'])=={'ExistingDuct','OtherExistingDuct'}
    mapped=package['source_infrastructure_carrier_mapping']['ExistingDuct']
    assert mapped['source_geometry']==original
    assert len(mapped['replacement_carrier_codes'])==2
    current={r['properties']['CODE']:r for r in package['layers']['INFRASTRUCTURE']}
    assert all(code in current for code in mapped['replacement_carrier_codes'])
    assert mapped['source_geometry_preserved'] is True
    assert first['ExistingDuct']['source_geometry']==mapped['source_geometry']


@pytest.mark.parametrize('mode', ['COLONNE MONTANTE','IMMEUBLE','FACADE'])
def test_source_fixed_indoor_route_and_carrier_are_not_renoded(engine,mode):
    geometry=engine('full_service_geometry');context=engine('design_metric_context')
    package=observed_transport()
    a,b=(500200.,9000000.),(500205.,9000005.)
    package['layers']['PTECH'] += [row('IndoorA',Point(a)),row('IndoorB',Point(b))]
    package['layers']['BOITE'] += [row('FloorA',Point(a),CODE_PTC='IndoorA'),row('FloorB',Point(b),CODE_PTC='IndoorB')]
    carrier=row('FixedIndoorDuct',LineString([a,b]),TYPE=mode,ORIGINE='IndoorA',EXTREMITE='IndoorB')
    cable=row('FixedIndoorCable',LineString([a,b]),MODE_POSE=mode,ORIGINE='FloorA',EXTREMITE='FloorB')
    package['layers']['INFRASTRUCTURE'].append(carrier)
    package['layers']['CABLE'].append(cable)
    package['association_expectations']['cable_paths']['FixedIndoorCable']=['FixedIndoorDuct']
    before=deepcopy((carrier,cable))
    with context.using_metric_crs('EPSG:32748'):
        geometry.stabilize_underground(package)
    assert next(r for r in package['layers']['INFRASTRUCTURE']if r['properties']['CODE']=='FixedIndoorDuct')==before[0]
    assert next(r for r in package['layers']['CABLE']if r['properties']['CODE']=='FixedIndoorCable')==before[1]


def test_all_source_support_codes_can_be_arbitrary_without_numeric_suffix(engine):
    geometry=engine('full_service_geometry');context=engine('design_metric_context')
    package=observed_transport()
    for record,code in zip(package['layers']['PTECH'],['OriginalSupportA','OriginalSupportB']):
        record['properties']['CODE']=code
    package['layers']['INFRASTRUCTURE'][0]['properties'].update(
        ORIGINE='OriginalSupportA',EXTREMITE='OriginalSupportB')
    package['layers']['BOITE'][0]['properties']['CODE_PTC']='OriginalSupportB'
    with context.using_metric_crs('EPSG:32748'):
        geometry.stabilize_underground(package)
    assert {r['properties']['CODE']for r in package['layers']['PTECH']}=={'OriginalSupportA','OriginalSupportB'}


def test_imported_nro_pm_transport_existing_duct_survives_real_adapter_and_noding(tmp_path,engine):
    adapter=engine('goal_network_adapter');geometry=engine('full_service_geometry')
    request=payload(tmp_path,1)
    to_source=Transformer.from_crs('EPSG:32748','EPSG:4326',always_xy=True).transform
    a,b=Point(499980,9200000),Point(499988,9200000)
    def source_row(code,g,**properties):return row(code,transform(to_source,g),**properties)
    request['layers']['SITE'].append(source_row('ObservedNRO',a,TYPE='NRO'))
    request['layers']['PTECH'] += [source_row('OriginalSupportA',a,TYPE='CHAMBRE'),
                                 source_row('OriginalSupportB',b,TYPE='CHAMBRE')]
    request['layers']['INFRASTRUCTURE'].append(source_row('ExistingDuct',LineString([a,b]),
        TYPE='SOUTERRAIN',ORIGINE='OriginalSupportA',EXTREMITE='OriginalSupportB',LONGUEUR=8.))
    request['layers']['CABLE'].append(source_row('ObservedTrunk',LineString([a,b]),
        TYPE_CABLE='TRANSPORT',MODE_POSE='SOUTERRAIN',ORIGINE='ObservedNRO',EXTREMITE='PM1',
        CODE_INFRA='ExistingDuct',CAPACITE=12,LONGUEUR=8.))
    result=create_project(request,RUNTIME)
    assert result['status']=='READY',result
    project=read(result['input_path']);prepared=prepare_project_model(project,RUNTIME)
    model=prepared['buildings']['B1'];target=model['entry_node'];entry=shape(model['slots'][0]['geometry'])
    line=LineString([b,entry])
    network=dict(metric_crs=project['metric_crs'],mode='COST',candidate_id='real-transport',districts=[dict(
        pm_code='PM1',root='root',points={'root':mapping(b),target:mapping(entry)},
        edges=[dict(from_node='root',to_node=target,geometry=mapping(line),length_m=line.length)],
        topology=dict(status='PASS',devices={},links=[dict(from_node='root',to_node=target,
            capacity=12,path_nodes=['root',target])]),buildings=prepared['buildings'],straightening=[])])
    package,_=adapter.adapt_goal_network(prepared['seed'],prepared['original'],prepared['profile'],network)
    inferred=[item for item in package['source_transport_inferred_attributes']if item['source_cable_code']=='ObservedTrunk']
    assert any(item['field']=='REF_PM'for item in inferred)
    evidence=next(item for item in package['field_evidence']if (item['layer'],item['code'],item['field'])==('CABLE','ObservedTrunk','REF_PM'))
    assert evidence['basis']=='GENERATED_DESIGN'
    assert evidence['review_status']=='PENDING_ENGINEERING_REVIEW'
    assert 'OBSERVED_TRANSPORT:ObservedTrunk'in evidence['source_refs']
    source_cable=deepcopy(prepared['original']['layers']['CABLE'][0]['geometry'])
    source_carrier=deepcopy(prepared['original']['layers']['INFRASTRUCTURE'][0]['geometry'])
    geometry.stabilize_underground(package)
    assert next(r for r in package['layers']['CABLE']if r['properties']['CODE']=='ObservedTrunk')['geometry']==source_cable
    mapped=package['source_infrastructure_carrier_mapping']['ExistingDuct']
    assert mapped['source_geometry']==source_carrier
    current={r['properties']['CODE']:r for r in package['layers']['INFRASTRUCTURE']}
    rebuilt=unary_union([shape(current[code]['geometry'])for code in mapped['replacement_carrier_codes']])
    project_coords=Transformer.from_crs('EPSG:4326','EPSG:32748',always_xy=True).transform
    assert transform(project_coords,rebuilt).hausdorff_distance(transform(project_coords,shape(source_carrier)))<=.0001
