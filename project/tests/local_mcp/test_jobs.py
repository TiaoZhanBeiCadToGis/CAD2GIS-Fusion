import json
import os
from pathlib import Path
import sys
import time

import pytest

from cad2gis.mcp.contracts import ToolError
from cad2gis.mcp.storage import McpSettings, atomic_json

WORKER = [sys.executable, str(Path(__file__).with_name('fixture_worker.py'))]
TERMINAL = {'SUCCEEDED', 'FAILED', 'CANCELLED', 'INTERRUPTED'}


def manager(tmp_path, **settings):
    from cad2gis.mcp.jobs import JobManager
    return JobManager(McpSettings((tmp_path,), tmp_path / 'state', **settings), worker_command=WORKER)


def wait_for(jobs, job_id, predicate=lambda state: state['status'] in TERMINAL):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        state = jobs.get(job_id)
        if predicate(state):
            return state
        time.sleep(0.03)
    raise AssertionError(f'Job did not reach expected state: {jobs.get(job_id)}')


def child_alive(pid):
    if os.name == 'nt':
        import win32api
        import win32con
        import win32process
        try:
            handle = win32api.OpenProcess(win32con.PROCESS_QUERY_INFORMATION, False, pid)
        except Exception:
            return False
        try:
            return win32process.GetExitCodeProcess(handle) == 259
        finally:
            handle.Close()
    stat = Path(f'/proc/{pid}/stat')
    return stat.exists() and stat.read_text().split()[2] != 'Z'


def test_runs_real_worker_and_persists_artifacts(tmp_path):
    with manager(tmp_path) as jobs:
        job = jobs.submit('INSPECT', {})
        done = wait_for(jobs, job['job_id'])
        assert done['status'] == 'SUCCEEDED'
        assert done['result'] == {'executed': True}
        assert len(done['artifacts']) == 1
        assert Path(done['output_dir'], 'result.txt').read_text(encoding='utf-8') == '真实子进程产物'
    with manager(tmp_path) as reopened:
        assert reopened.get(job['job_id'])['status'] == 'SUCCEEDED'


def test_request_key_is_persistent_and_bound_to_request(tmp_path):
    with manager(tmp_path) as jobs:
        first = jobs.submit('INSPECT', {}, request_key='same')
        assert jobs.submit('INSPECT', {}, request_key='same')['job_id'] == first['job_id']
        with pytest.raises(ToolError) as caught:
            jobs.submit('INSPECT', {'mode': 'fail'}, request_key='same')
        assert caught.value.code == 'REQUEST_KEY_CONFLICT'
        wait_for(jobs, first['job_id'])
    with manager(tmp_path) as reopened:
        assert reopened.submit('INSPECT', {}, request_key='same')['job_id'] == first['job_id']


def test_lock_is_exclusive_and_released_on_close(tmp_path):
    with manager(tmp_path):
        with pytest.raises(ToolError) as caught:
            manager(tmp_path)
        assert caught.value.code == 'STATE_ROOT_BUSY'
    with manager(tmp_path):
        pass


def test_recovers_nonterminal_job_as_interrupted_without_pid_actions(tmp_path):
    with manager(tmp_path) as jobs:
        job = jobs.submit('INSPECT', {})
        done = wait_for(jobs, job['job_id'])
    done.update(status='RUNNING', pid=os.getpid())
    atomic_json(tmp_path / 'state/jobs' / job['job_id'] / 'state.json', done)
    with manager(tmp_path) as reopened:
        state = reopened.get(job['job_id'])
        assert state['status'] == 'INTERRUPTED'
        assert state['error']['code'] == 'JOB_INTERRUPTED'


def test_queue_limit_and_queued_cancel(tmp_path):
    with manager(tmp_path, queue_limit=2) as jobs:
        first = jobs.submit('INSPECT', {'mode': 'sleep'})
        wait_for(jobs, first['job_id'], lambda s: bool(s['events']))
        second = jobs.submit('INSPECT', {})
        with pytest.raises(ToolError) as caught:
            jobs.submit('INSPECT', {})
        assert caught.value.code == 'QUEUE_FULL'
        assert jobs.cancel(second['job_id'])['status'] == 'CANCELLED'
        jobs.cancel(first['job_id'])
        assert wait_for(jobs, first['job_id'])['status'] == 'CANCELLED'
        assert not (Path(second['output_dir']) / 'result.txt').exists()


@pytest.mark.parametrize(('action', 'want', 'code'), [
    ('cancel', 'CANCELLED', None), ('timeout', 'FAILED', 'JOB_TIMEOUT'),
])
def test_cancellation_and_timeout_stop_owned_child(tmp_path, action, want, code):
    with manager(tmp_path, timeouts={'INSPECT': 1.0 if action == 'timeout' else 30}) as jobs:
        job = jobs.submit('INSPECT', {'mode': 'sleep'})
        running = wait_for(jobs, job['job_id'], lambda s: bool(s['events']))
        pid = running['events'][0]['child_pid']
        assert child_alive(pid)
        if action == 'cancel':
            jobs.cancel(job['job_id'])
        done = wait_for(jobs, job['job_id'])
        assert done['status'] == want
        if code:
            assert done['error']['code'] == code
        assert not child_alive(pid)
        assert jobs.cancel(job['job_id'])['status'] == want


@pytest.mark.parametrize(('mode', 'code'), [('fail', 'FIXTURE_FAILURE'), ('silent', 'WORKER_FAILED')])
def test_worker_failures_are_not_success(tmp_path, mode, code):
    with manager(tmp_path) as jobs:
        job = jobs.submit('INSPECT', {'mode': mode})
        done = wait_for(jobs, job['job_id'])
        assert done['status'] == 'FAILED'
        assert done['error']['code'] == code


def test_close_cancels_running_jobs_and_releases_root(tmp_path):
    jobs = manager(tmp_path)
    job = jobs.submit('INSPECT', {'mode': 'sleep'})
    running = wait_for(jobs, job['job_id'], lambda s: bool(s['events']))
    pid = running['events'][0]['child_pid']
    jobs.close()
    assert not child_alive(pid)
    with manager(tmp_path) as reopened:
        assert reopened.get(job['job_id'])['status'] == 'CANCELLED'


def test_job_ids_cannot_escape_state_root(tmp_path):
    with manager(tmp_path) as jobs:
        with pytest.raises(ToolError) as caught:
            jobs.get('../outside')
        assert caught.value.code == 'JOB_NOT_FOUND'


def test_worker_encoding_is_independent_of_agent_environment(tmp_path, monkeypatch):
    monkeypatch.setenv('PYTHONIOENCODING', 'ascii')
    with manager(tmp_path) as jobs:
        job = jobs.submit('INSPECT', dict(mode='unicode'))
        done = wait_for(jobs, job['job_id'])
        assert done['status'] == 'SUCCEEDED', done
        assert done['events'][0]['message'] == '中文进度'


@pytest.mark.parametrize('phase', ['mkdir', 'final_save', 'cleanup'])
def test_storage_or_cleanup_failure_does_not_silently_abandon_queue(tmp_path, monkeypatch, phase):
    from cad2gis.mcp import jobs as module
    original_mkdir, original_save, original_close = Path.mkdir, module.JobManager._save, module.OwnedProcess.close
    triggered = []

    def fail_mkdir(path, *args, **kwargs):
        if path.name == 'output' and not triggered:
            triggered.append(True)
            raise OSError(28, 'controlled disk full')
        return original_mkdir(path, *args, **kwargs)

    def fail_save(manager, state):
        if state['status'] == 'SUCCEEDED' and not triggered:
            triggered.append(True)
            raise OSError(28, 'controlled disk full')
        return original_save(manager, state)

    def fail_close(process):
        original_close(process)
        if not triggered:
            triggered.append(True)
            raise OSError(5, 'controlled cleanup failure')

    if phase == 'mkdir':
        monkeypatch.setattr(Path, 'mkdir', fail_mkdir)
    elif phase == 'final_save':
        monkeypatch.setattr(module.JobManager, '_save', fail_save)
    else:
        monkeypatch.setattr(module.OwnedProcess, 'close', fail_close)
    with manager(tmp_path) as jobs:
        first = jobs.submit('INSPECT', {})
        done = wait_for(jobs, first['job_id'])
        assert triggered
        assert done['status'] == 'FAILED', done
        assert done['error']['code'] in {'STORAGE_UNAVAILABLE', 'WORKER_CLEANUP_FAILED'}
        assert jobs.thread.is_alive()
        if phase != 'cleanup':
            with pytest.raises(ToolError) as caught:
                jobs.submit('INSPECT', {})
            assert caught.value.code == 'STORAGE_UNAVAILABLE'
