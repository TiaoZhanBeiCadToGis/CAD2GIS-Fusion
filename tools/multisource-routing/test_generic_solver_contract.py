import json
from pathlib import Path

import eja_solver as solver
from generic_project_import import create_project
from generic_source_contract import freeze_input_contract
from test_generic_project_import import payload,RUNTIME


def test_core_accepts_data_driven_counts_and_keeps_inventory_guard(tmp_path):
    result=create_project(payload(tmp_path,2),runtime_root=RUNTIME)
    project=json.loads(Path(result['input_path']).read_text('utf8'))
    inp=tmp_path/'fixed';inp.mkdir()
    original=project['original'];original['metric_crs']=project['metric_crs']
    model=project['buildings'];contract=freeze_input_contract(original,model,project['metric_crs'])
    for name,value in [('original-records',original),('buildings',model),('source-contract',contract)]:
        (inp/(name+'.json')).write_text(json.dumps(value),'utf8')
    request=dict(input_directory=str(inp),metric_crs=project['metric_crs'],root_code='PM1')
    actual,buildings=solver.source_contract(request)
    assert len(buildings)==2 and len(actual['layers']['IMB'])==2
    broken=original.copy();broken['layers']=dict(original['layers'],BOITE=original['layers']['BOITE'][:-1])
    (inp/'original-records.json').write_text(json.dumps(broken),'utf8')
    import pytest
    with pytest.raises(ValueError):solver.source_contract(request)


def test_export_contract_preserves_imported_multiple_sites_not_fixed_one_pm(tmp_path):
    import pytest
    # Structural export checker remains strict 141 fields; real source identity
    # check must permit several observed SITE instead of requiring one.
    request=payload(tmp_path,3,2)
    result=create_project(request,runtime_root=RUNTIME)
    project=json.loads(Path(result['input_path']).read_text('utf8'))
    package=dict(schema=solver_schema(),layers=project['original']['layers'],publication_status='PROVISIONAL')
    assert solver.validate_export_contract(package)['site']==2


def solver_schema():
    from generic_project_import import schema_from_runtime
    return schema_from_runtime(RUNTIME)
