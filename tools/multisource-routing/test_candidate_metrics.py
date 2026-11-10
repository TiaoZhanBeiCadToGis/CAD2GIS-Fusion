import importlib.util,json,sys
from pathlib import Path
import pytest
ROOT=Path(__file__).resolve().parents[2]
ENGINE=ROOT/'.codex-build/fiberweave-cold-start-integration/package/fiberweave/engine/cold_runtime'
sys.path[:0]=[str(ENGINE),str(ENGINE/'multisource_runtime')]
spec=importlib.util.spec_from_file_location('current_metrics',Path(__file__).with_name('candidate_metrics.py'));module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)

@pytest.fixture
def original():
    source=ROOT/'project/data/output/local_confidential/plugin_demo_analysis/g70_eja_joint_optimization_20261103/inputs-01'
    return json.loads((source/'original-records.json').read_text('utf8')),json.loads((source/'source-profile.json').read_text('utf8'))

def test_eja_manual_uses_existing_2048_source_catalog(original):
    result=module.manual_summary(*original)
    assert result['total_without_contingency_mad']==pytest.approx(1183519.9552,abs=.01)
    assert result['pm_pricing'][0]['capacity']==2048
    assert result['pm_pricing'][0]['assigned_ports']==1116
    assert result['cost_components_without_contingency_mad']['pm']==160000
    assert result['length_fields']['CABLE']['field_total_m']==pytest.approx(3328.913657,abs=.001)

def test_missing_pm_price_is_not_silently_zero(original):
    data,profile=original;profile['pm_specs']=[[256,35000],[512,50000],[1024,80000]]
    with pytest.raises(ValueError,match='MANUAL_PM_PRICE_NOT_AVAILABLE'):module.manual_summary(data,profile)

def test_unknown_civil_type_does_not_get_a_default_price(original):
    data,profile=original;row=data['layers']['INFRASTRUCTURE'][0];row.get('properties',row)['TYPE']='UNCONFIRMED'
    with pytest.raises(ValueError,match='UNPRICED_MANUAL_CIVIL_MODE'):module.manual_summary(data,profile)
