"""Plan's observed binary encoding is equivalent, never an asset mutation."""
from copy import deepcopy

import pytest
from pyproj import Transformer
from shapely.geometry import LineString,mapping,shape
from shapely.ops import transform

from test_design_metric_context import engine


@pytest.fixture
def plan_metadata():
    # Actual JAD-MAR-BAT-0001 values from the frozen Plan source. Coordinates
    # and demand are retained verbatim; this is a small read-only source fixture.
    before=dict(geometry=dict(type='Point',coordinates=[-8.529876321895596,33.223546758176624]),
        properties=dict(CODE='JAD-MAR-BAT-0001',NB_LOC_TOT=14,NB_LOC_RES=12,NB_LOC_PRO=2,
            NB_ETAGE=4,SOUS_SOL_COMMUN='0',SOUS_SOL='NON',COL_MONTANTE='OUI',
            NUM_GESTIONNAIRE='0',REF_PLAQUE='JAD-MAR',BPE_CODE='PBO-JAD-MAR-0031'))
    after=deepcopy(before)
    after['properties'].update(SOUS_SOL_COMMUN='NON',BPE_CODE='PBO-DESIGN-0001')
    event=dict(layer='IMB',code='JAD-MAR-BAT-0001',field='SOUS_SOL_COMMUN',value='NON',raw_value='0',
        basis='RULE_INFERRED',rule_id='DOMAIN_BINARY_FLAG_TO_FRENCH_YN',
        source_refs=['OFFICIAL_VALUE_DOMAIN:IMB.SOUS_SOL_COMMUN'])
    package=dict(layers=dict(IMB=[after]),field_evidence=[event])
    return before,package


def check(adapter,before,package):
    return adapter.validate_fixed_building_metadata(package,{before['properties']['CODE']:before},
        dict(value_domain_profile='morocco'))


def test_actual_plan_zero_to_non_keeps_geometry_demand_and_records_canonical_equivalence(engine,plan_metadata):
    before,package=plan_metadata;original=deepcopy((before,package))
    adapter=engine('goal_network_adapter')
    proof=check(adapter,before,package)
    assert len(proof)==1
    assert proof[0]['field']=='SOUS_SOL_COMMUN'
    assert proof[0]['source_value']=='0' and proof[0]['delivery_value']=='NON'
    assert (before,package)==original


def test_real_adapter_replays_plan_binary_source_encoding_before_fixed_metadata_guard(tmp_path,engine):
    from test_generic_indoor_tree import _ready_branch
    from test_generic_project_import import RUNTIME
    from generic_project_model import prepare_project_model
    project=_ready_branch(tmp_path)
    project['original']['layers']['IMB'][0]['properties']['SOUS_SOL_COMMUN']='0'
    prepared=prepare_project_model(project,RUNTIME)
    tf=Transformer.from_crs('EPSG:4326',project['metric_crs'],always_xy=True).transform
    root=transform(tf,shape(project['original']['layers']['SITE'][0]['geometry']))
    entry=shape(prepared['buildings']['B1']['slots'][0]['geometry']);line=LineString([root,entry]);target='entry:B1'
    network=dict(metric_crs=project['metric_crs'],mode='COST',candidate_id='plan-flag',districts=[dict(
        pm_code='PM1',root='root',points={'root':mapping(root),target:mapping(entry)},
        edges=[dict(from_node='root',to_node=target,geometry=mapping(line),length_m=line.length)],
        topology=dict(status='PASS',devices={},links=[dict(from_node='root',to_node=target,
            capacity=48,path_nodes=['root',target])]),buildings=prepared['buildings'],straightening=[])])
    package,audit=engine('goal_network_adapter').adapt_goal_network(prepared['seed'],prepared['original'],prepared['profile'],network)
    imb=package['layers']['IMB'][0]
    assert imb['properties']['SOUS_SOL_COMMUN']=='NON'
    assert imb['geometry']==prepared['seed']['layers']['IMB'][0]['geometry']
    assert imb['properties']['NB_LOC_TOT']==3
    assert audit['fixed_source_binary_normalizations'][0]['source_value']=='0'


@pytest.mark.parametrize('defect',['missing','wrong_raw','wrong_value','wrong_rule','wrong_basis','wrong_domain_ref','duplicate'])
def test_binary_equivalence_needs_exact_official_normalization_evidence(engine,plan_metadata,defect):
    before,package=plan_metadata;event=package['field_evidence'][0]
    if defect=='missing':package['field_evidence']=[]
    elif defect=='wrong_raw':event['raw_value']='1'
    elif defect=='wrong_value':event['value']='OUI'
    elif defect=='wrong_rule':event['rule_id']='OTHER_RULE'
    elif defect=='wrong_basis':event['basis']='GENERATED_DESIGN'
    elif defect=='wrong_domain_ref':event['source_refs']=[]
    elif defect=='duplicate':package['field_evidence'].append(deepcopy(event))
    with pytest.raises(ValueError,match='GOAL_FIXED_BUILDING_METADATA_CHANGED'):
        check(engine('goal_network_adapter'),before,package)


@pytest.mark.parametrize('field,value',[('NB_LOC_TOT',15),('NB_LOC_RES',13),('NB_ETAGE',5),
    ('REF_PLAQUE','OTHER'),('NUM_GESTIONNAIRE','NON'),('SOUS_SOL_COMMUN','OUI'),('geometry',None)])
def test_plan_nonbinary_metadata_quantities_and_exact_point_are_still_immutable(engine,plan_metadata,field,value):
    before,package=plan_metadata;row=package['layers']['IMB'][0]
    if field=='geometry':row['geometry']['coordinates'][0]+=1e-10
    else:
        row['properties'][field]=value
        # Even a convincing-looking normalization event cannot turn an ordinary
        # numeric/text attribute into an official binary domain.
        if field=='NUM_GESTIONNAIRE':
            event=deepcopy(package['field_evidence'][0]);event.update(field=field,raw_value='0',value='NON',
                source_refs=['OFFICIAL_VALUE_DOMAIN:IMB.NUM_GESTIONNAIRE'])
            package['field_evidence'].append(event)
    with pytest.raises(ValueError,match='GOAL_FIXED_BUILDING_METADATA_CHANGED'):
        check(engine('goal_network_adapter'),before,package)
