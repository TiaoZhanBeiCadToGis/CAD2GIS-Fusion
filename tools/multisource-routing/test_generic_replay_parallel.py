"""Real spawned processes isolate mode globals and retain complete results."""
import os
from pathlib import Path
import time
import subprocess
import sys
from types import SimpleNamespace

import pytest


def mode_probe(request,mode):
    # A module global changed in one mode must never leak to its peer.
    global MODE_STATE
    MODE_STATE=mode
    folder=Path(request['folder'])
    (folder/(mode+'.started')).write_text(str(os.getpid()),encoding='utf8')
    if request.get('barrier'):
        until=time.monotonic()+10
        while not all((folder/(other+'.started')).is_file()for other in ('COST','LENGTH')):
            if time.monotonic()>until:raise RuntimeError('MODES_DID_NOT_OVERLAP')
            time.sleep(.01)
    if request.get('fail')==mode:raise ValueError('EXPLICIT_MODE_FAILURE')
    if request.get('exit')==mode:os._exit(17)
    if request.get('linger')==mode:time.sleep(30)
    return dict(mode=mode,complete_choices=['combination-0','combination-1'],selected='combination-1',state=MODE_STATE)


def test_real_spawn_modes_overlap_and_are_distinct_processes(tmp_path):
    from generic_replay_parallel import run_modes
    output=run_modes(dict(folder=str(tmp_path),barrier=True),mode_probe,workers=2)
    assert list(output)==['COST','LENGTH']
    pids=[int((tmp_path/(mode+'.started')).read_text())for mode in output]
    assert len(set(pids))==2 and os.getpid()not in pids
    assert all(value['state']==mode for mode,value in output.items())


def test_serial_and_spawn_results_are_equal_without_dropping_choices(tmp_path):
    from generic_replay_parallel import run_modes
    serial=run_modes(dict(folder=str(tmp_path)),mode_probe,workers=1)
    parallel=run_modes(dict(folder=str(tmp_path)),mode_probe,workers=2)
    assert parallel==serial
    assert all(len(row['complete_choices'])==2 for row in parallel.values())


@pytest.mark.parametrize('failure',['fail','exit'])
def test_mode_exception_or_abrupt_exit_never_returns_partial_success(tmp_path,failure):
    from generic_replay_parallel import run_modes
    import multiprocessing
    before={p.pid for p in multiprocessing.active_children()}
    with pytest.raises(RuntimeError,match='WHOLE_REPLAY_MODE_FAILED:COST'):
        run_modes(dict(folder=str(tmp_path),barrier=True,linger='LENGTH',**{failure:'COST'}),mode_probe,workers=2)
    assert {p.pid for p in multiprocessing.active_children()}<=before


@pytest.mark.parametrize('workers',[0,3,True,1.5,'2'])
def test_only_explicit_one_or_two_workers_allowed(tmp_path,workers):
    from generic_replay_parallel import run_modes
    with pytest.raises(ValueError,match='WHOLE_REPLAY_WORKERS'):
        run_modes(dict(folder=str(tmp_path)),mode_probe,workers=workers)


def test_failed_tree_cleanup_still_terminates_process(monkeypatch):
    import generic_replay_parallel as scheduler
    if os.name!='nt':pytest.skip('Windows tree cancellation fallback')
    state=dict(alive=True,closed=False)
    process=SimpleNamespace(pid=123,join=lambda **kw:None,is_alive=lambda:state['alive'],
        terminate=lambda:state.update(alive=False),close=lambda:state.update(closed=True))
    def unavailable(*args,**kwargs):raise subprocess.TimeoutExpired('taskkill',10)
    monkeypatch.setattr(scheduler.subprocess,'run',unavailable)
    scheduler._stop(process)
    assert state==dict(alive=False,closed=True)


def test_script_entry_supports_windows_mp_main(tmp_path):
    script=tmp_path/'spawn_entry.py'
    script.write_text('import sys,os,json\n'
        +'sys.path.insert(0,'+repr(str(Path(__file__).parent))+')\n'
        +'from generic_replay_parallel import run_modes\n'
        +'def worker(request,mode):return dict(mode=mode,pid=os.getpid())\n'
        +"if __name__=='__main__':print(json.dumps(run_modes({},worker)))\n",encoding='utf8')
    result=subprocess.run([sys.executable,str(script)],capture_output=True,text=True,timeout=20)
    assert result.returncode==0,result.stderr
    import json
    values=json.loads(result.stdout)
    assert set(values)=={'COST','LENGTH'}
    assert values['COST']['pid']!=values['LENGTH']['pid']


def test_run_parent_checks_pins_before_and_after_modes(monkeypatch):
    import generic_project_replay as replay
    import generic_replay_parallel as scheduler
    events=[]
    monkeypatch.setattr(replay,'verify_inputs',lambda request:events.append('pins'))
    def modes(request,worker,*,workers):
        assert worker is replay.run_mode
        events.append(('modes',workers));return {'COST':'c','LENGTH':'l'}
    monkeypatch.setattr(scheduler,'run_modes',modes)
    assert replay.run({'project':{}})=={'COST':'c','LENGTH':'l'}
    assert events==['pins',('modes',2),'pins']


def test_mode_retains_all_combinations_order_and_rejection_semantics(tmp_path,monkeypatch):
    import generic_project_replay as replay
    import generic_upstream_contract
    from generic_project_import import write,read
    monkeypatch.setitem(sys.modules,'eja_solver',SimpleNamespace(selection_key=lambda row,mode:row['rank']))
    monkeypatch.setattr(generic_upstream_contract,'resolve_upstream_plan',lambda project:dict(enabled=True))
    children=[]
    for pm in ('PM1','PM2'):
        folder=tmp_path/pm;path=tmp_path/(pm+'.json');write(path,dict(output_directory=str(folder)));children.append(str(path))
        for mode in ('COST','LENGTH'):
            write(folder/'replays'/mode/'ledger.json',[dict(status='PASS',candidate=pm+'-'+str(j),rank=j)for j in range(3)])
    calls=[]
    def perform(request,mode,choice,label):
        calls.append(tuple(row['candidate']for row in choice))
        if label=='combination-1':raise ValueError('EXPLICIT_INVALID_COMBINATION')
        folder=tmp_path/'whole-project-replays'/mode/label
        write(folder/'design-records.json',dict(mode=mode,candidate=label))
        return dict(status='PASS',candidate=label,directory=str(folder),rank=int(label.split('-')[-1]))
    monkeypatch.setattr(replay,'replay',perform)
    request=dict(output_directory=str(tmp_path),root_requests=children,project={'settings':{}})
    winner=replay.run_mode(request,'COST')
    assert calls==[('PM1-0','PM2-0'),('PM1-1','PM2-0'),('PM1-2','PM2-0'),
        ('PM1-0','PM2-1'),('PM1-0','PM2-2'),('PM1-1','PM2-1'),('PM1-1','PM2-2'),
        ('PM1-2','PM2-1'),('PM1-2','PM2-2')]
    ledger=read(tmp_path/'whole-project-replays/COST/ledger.json')
    assert len(ledger)==9 and ledger[1]['status']=='REJECTED'
    assert ledger[1]['error']=='EXPLICIT_INVALID_COMBINATION'
    assert winner['candidate']=='combination-0'
    assert read(tmp_path/'delivery/COST/selection.json')['full_replays']==9
