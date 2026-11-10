from pathlib import Path
import importlib
import pytest
from generic_project_import import read,write,sha
from test_design_metric_context import engine


def candidate(tmp_path,label,cost,length,status='PASS'):
    folder=tmp_path/label/'delivery'
    for mode in ('COST','LENGTH'):
        write(folder/mode/'design-records.json',dict(label=label,mode=mode))
        write(folder/mode/'accounting.json',dict(total_cost=cost,total_mad=cost,length_objective_m=length,currency='MAD'))
        write(folder/mode/'solver-proof.json',dict(status=status,geometry_rechecked=True,complete_demand=[3,3,18],explicit_pm_ownership=[dict(source_imb='B1',pm_code=label)]))
        write(folder/mode/'well-review.json',dict(review_complete=True,pending_pair_count=0))
    return dict(id=label,status='PASS',solver_directory=str(tmp_path/label),assignment_proof=dict(root_assignments={'B1':label}))


def test_each_goal_uses_full_replay_accounting_and_retains_baseline(tmp_path):
    api=importlib.import_module('generic_assignment_portfolio')
    original=candidate(tmp_path,'BASELINE',100,100)
    cheap=candidate(tmp_path,'CHEAPER',80,110)
    short=candidate(tmp_path,'SHORTER',110,75)
    broken=candidate(tmp_path,'UNVERIFIED',1,1,status='REJECTED')
    source=tmp_path/'source.json';write(source,{'original':'unchanged'});pin=sha(source)
    result=api.select_portfolio([original,cheap,short,broken],tmp_path/'selected',expected_demand=[3,3,18])
    assert result['COST']['assignment_id']=='CHEAPER'
    assert result['LENGTH']['assignment_id']=='SHORTER'
    assert read(tmp_path/'selected/delivery/COST/design-records.json')['label']=='CHEAPER'
    assert read(tmp_path/'selected/delivery/LENGTH/design-records.json')['label']=='SHORTER'
    assert read(tmp_path/'selected/delivery/COST/solver-proof.json')['pm_assignment']['root_assignments']=={'B1':'CHEAPER'}
    assert sha(source)==pin
    ledger=read(tmp_path/'selected/pm-assignment-portfolio.json')
    assert len(ledger['candidates'])==4 and ledger['baseline_retained'] is True
    assert ledger['candidates'][-1]['status']=='REJECTED'


def test_proxy_distance_cannot_select_unreplayed_or_incomplete_variant(tmp_path):
    api=importlib.import_module('generic_assignment_portfolio')
    base=candidate(tmp_path,'BASELINE',100,100)
    pending=dict(id='PROXY_BEST',status='FAILED',error='SOURCE_CAPACITY',assignment_proof={'weighted_route_m':1})
    wrong=candidate(tmp_path,'MISSING_BUILDING',1,1)
    for mode in ('COST','LENGTH'):
        path=Path(wrong['solver_directory'])/'delivery'/mode/'solver-proof.json'
        proof=read(path);proof['complete_demand']=[2,2,12];write(path,proof)
    result=api.select_portfolio([base,pending,wrong],tmp_path/'selected',expected_demand=[3,3,18])
    assert all(row['assignment_id']=='BASELINE'for row in result.values())


def test_full_network_portfolio_reselects_after_upstream_changes_objective(tmp_path,engine):
    from generic_upstream_contract import PLANNED_SCOPE
    from generic_source_context import context_sha256
    from generic_upstream_package import build_upstream_package
    from generic_project_import import DEFAULT_PRICES
    from test_generic_upstream_package import baseline,route
    engine('design_metric_context').set_metric_crs('EPSG:32748')
    package,profile=baseline(engine)
    package,_=build_upstream_package(package,route(),DEFAULT_PRICES,profile=profile,engine=engine)
    api=importlib.import_module('generic_assignment_portfolio')
    downstream_winner=candidate(tmp_path,'DOWNSTREAM_BEST',140,210)
    full_winner=candidate(tmp_path,'FULL_BEST',130,180)
    for row in [downstream_winner,full_winner]:
        for mode in ('COST','LENGTH'):
            path=Path(row['solver_directory'])/'delivery'/mode/'accounting.json'
            account=read(path);account.update(estimate_scope=PLANNED_SCOPE,
                planned_upstream_contract_sha256=context_sha256(package['planned_upstream_contract']));write(path,account)
            write(path.parent/'design-records.json',package)
            proof=read(path.parent/'solver-proof.json');proof['complete_demand']=[1,1,12];write(path.parent/'solver-proof.json',proof)
    winners=api.select_portfolio([downstream_winner,full_winner],tmp_path/'selected',expected_demand=[1,1,12],expected_scope=PLANNED_SCOPE)
    assert all(row['assignment_id']=='FULL_BEST'for row in winners.values())


def test_downstream_cannot_be_relabelled_as_new_full_network(tmp_path):
    from generic_upstream_contract import PLANNED_SCOPE
    api=importlib.import_module('generic_assignment_portfolio')
    fake=candidate(tmp_path,'ONLY_DOWNSTREAM',1,1)
    for mode in ('COST','LENGTH'):
        path=Path(fake['solver_directory'])/'delivery'/mode/'accounting.json'
        account=read(path);account['estimate_scope']=PLANNED_SCOPE;write(path,account)
    with pytest.raises(ValueError,match='NO_VERIFIED_PM_ASSIGNMENT'):
        api.select_portfolio([fake],tmp_path/'selected',expected_demand=[3,3,18],expected_scope=PLANNED_SCOPE)


def test_no_verified_original_or_candidate_does_not_publish(tmp_path):
    api=importlib.import_module('generic_assignment_portfolio')
    with pytest.raises(ValueError,match='NO_VERIFIED_PM_ASSIGNMENT'):
        api.select_portfolio([dict(id='BASELINE',status='FAILED')],tmp_path/'selected',expected_demand=[3,3,18])


@pytest.mark.parametrize('change',['scope','currency','context'])
def test_scope_currency_and_frozen_upstream_context_cannot_be_mixed(tmp_path,change):
    api=importlib.import_module('generic_assignment_portfolio')
    base=candidate(tmp_path,'BASELINE',100,100);bad=candidate(tmp_path,'FALSE_CHEAP',1,1)
    for row in [base,bad]:
        for mode in ('COST','LENGTH'):
            path=Path(row['solver_directory'])/'delivery'/mode/'accounting.json';account=read(path)
            account.update(estimate_scope='PM_TO_IMB_WITH_SOURCE_UPSTREAM_PENDING',source_upstream_context={'context_sha256':'a'*64})
            if row is bad:
                if change=='scope':account['estimate_scope']='FULL_NETWORK_STRICT'
                elif change=='currency':account['currency']='EUR'
                else:account['source_upstream_context']['context_sha256']='b'*64
            write(path,account)
    result=api.select_portfolio([base,bad],tmp_path/'selected',expected_demand=[3,3,18],
        expected_scope='PM_TO_IMB_WITH_SOURCE_UPSTREAM_PENDING',expected_currency='MAD',expected_context_sha256='a'*64)
    assert all(row['assignment_id']=='BASELINE'for row in result.values())
