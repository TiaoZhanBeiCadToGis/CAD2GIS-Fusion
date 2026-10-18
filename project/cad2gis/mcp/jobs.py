"""Durable serial jobs; protocol requests never wait for CAD execution."""
from collections import deque
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import logging
from pathlib import Path
from queue import Empty, Queue
import re
import sys
import threading
import time
from uuid import uuid4

from .contracts import ToolError
from .processes import OwnedProcess, RootLock
from .storage import PROJECT_ROOT, McpSettings, atomic_json, register_artifacts

TERMINAL = {'SUCCEEDED', 'FAILED', 'CANCELLED', 'INTERRUPTED'}
JOB_ID = re.compile(r'^J-[0-9a-f]{32}$')


def now():
    return datetime.now(timezone.utc).isoformat()


class JobManager:
    def __init__(self, settings: McpSettings, worker_command=None):
        self.settings = settings
        self.root = settings.state_root
        self.root.mkdir(parents=True, exist_ok=True)
        self.owner = RootLock(self.root / 'owner.lock')
        self.command = worker_command or [sys.executable, '-m', 'services.mcp_worker']
        self.condition = threading.Condition(threading.RLock())
        self.queue = deque()
        self.states = {}
        self.stopping = False
        self.closed = False
        self.unavailable = None
        try:
            for path in (self.root / 'jobs').glob('J-*/state.json'):
                if not JOB_ID.fullmatch(path.parent.name) or path.parent.is_symlink():
                    continue
                state = json.loads(path.read_text(encoding='utf-8'))
                if state['status'] not in TERMINAL:
                    state.update(status='INTERRUPTED', updated_at=now(),
                                 error=ToolError('JOB_INTERRUPTED', 'Server stopped before completion', True).record())
                    atomic_json(path, state)
                self.states[state['job_id']] = state
            self.thread = threading.Thread(target=self._dispatch, name='cad2gis-mcp-jobs', daemon=True)
            self.thread.start()
        except Exception:
            self.owner.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def _path(self, job_id):
        if not JOB_ID.fullmatch(str(job_id)) or job_id not in self.states:
            raise ToolError('JOB_NOT_FOUND', 'Unknown job')
        return self.root / 'jobs' / job_id

    def _save(self, state):
        state['updated_at'] = now()
        atomic_json(self.root / 'jobs' / state['job_id'] / 'state.json', state)

    def _degrade(self, exc, active=None):
        """Keep reads alive but never accept jobs after losing durable operation."""
        error = exc if isinstance(exc, ToolError) else ToolError('STORAGE_UNAVAILABLE', str(exc), True)
        with self.condition:
            self.unavailable = error
            for state in self.states.values():
                if state['status'] not in TERMINAL or state is active:
                    state.update(status='FAILED', result=None, error=error.record())
                    try:
                        self._save(state)
                    except Exception:
                        logging.exception('Cannot persist failed job %s; recovery will mark it interrupted', state['job_id'])
            self.queue.clear()
            self.condition.notify_all()

    def submit(self, kind, request, request_key=None):
        if kind not in self.settings.timeouts:
            raise ToolError('INVALID_REQUEST', 'Unsupported operation')
        request = deepcopy(request)
        digest = hashlib.sha256(json.dumps([kind, request], sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        with self.condition:
            if self.unavailable:
                raise self.unavailable
            if self.stopping:
                raise ToolError('SERVER_STOPPING', 'Server is shutting down')
            key_path = None
            if request_key is not None:
                key_path = self.root / 'requests' / (hashlib.sha256(request_key.encode()).hexdigest() + '.json')
                if key_path.is_file():
                    saved = json.loads(key_path.read_text(encoding='utf-8'))
                    if saved['digest'] != digest:
                        raise ToolError('REQUEST_KEY_CONFLICT', 'Request key already identifies different content')
                    return self.get(saved['job_id'])
            if sum(state['status'] not in TERMINAL for state in self.states.values()) >= self.settings.queue_limit:
                raise ToolError('QUEUE_FULL', 'Local task queue is full', True)
            job_id = 'J-' + uuid4().hex
            directory = self.root / 'jobs' / job_id
            state = dict(job_id=job_id, kind=kind, status='QUEUED', created_at=now(),
                         updated_at=now(), result=None, error=None, artifacts=[],
                         output_dir=str(directory / 'output'), event_count=0)
            try:
                atomic_json(directory / 'request.json', request)
                self.states[job_id] = state
                self._save(state)
                if key_path is not None:
                    atomic_json(key_path, dict(job_id=job_id, digest=digest))
            except OSError as exc:
                self._degrade(exc, state)
                raise self.unavailable from exc
            self.queue.append(job_id)
            self.condition.notify_all()
            return self.get(job_id)

    def get(self, job_id, after_event=0, limit=50):
        if type(after_event) is not int or after_event < 0 or type(limit) is not int or not 1 <= limit <= 200:
            raise ToolError('INVALID_PAGE', 'Event limit must be between 1 and 200')
        with self.condition:
            path = self._path(job_id)
            state = deepcopy(self.states[job_id])
            events = []
            event_path = path / 'events.jsonl'
            if event_path.is_file():
                for line in event_path.read_text(encoding='utf-8').splitlines():
                    event = json.loads(line)
                    if event['event_id'] > after_event:
                        events.append(event)
                        if len(events) >= limit:
                            break
            state['events'] = events
            state['next_event'] = events[-1]['event_id'] if events else after_event
            return state

    def cancel(self, job_id):
        with self.condition:
            self._path(job_id)
            state = self.states[job_id]
            if state['status'] not in TERMINAL:
                state['status'] = 'CANCELLED' if state['status'] == 'QUEUED' else 'CANCEL_REQUESTED'
                try:
                    self._save(state)
                except OSError as exc:
                    self._degrade(exc, state)
                    raise self.unavailable from exc
                self.condition.notify_all()
            return self.get(job_id)

    def _event(self, state, message):
        with self.condition:
            if state['status'] in TERMINAL:
                return
            state['event_count'] += 1
            event = {**message, 'event_id': state['event_count'], 'timestamp': now()}
            with (self._path(state['job_id']) / 'events.jsonl').open('a', encoding='utf-8') as stream:
                stream.write(json.dumps(event, ensure_ascii=False) + '\n')
                stream.flush()
            self._save(state)

    def _dispatch(self):
        while True:
            state = None
            try:
                with self.condition:
                    while not self.queue and not self.stopping:
                        self.condition.wait()
                    if self.stopping:
                        return
                    job_id = self.queue.popleft()
                    state = self.states[job_id]
                    if state['status'] in TERMINAL:
                        continue
                    state.update(status='RUNNING', started_at=now())
                    self._save(state)
                self._execute(state)
            except Exception as exc:
                self._degrade(exc, state)

    def _execute(self, state):
        directory = self._path(state['job_id'])
        output = Path(state['output_dir'])
        started = time.monotonic()
        error, result, group = None, None, None
        cancelled = False
        try:
            output.mkdir(parents=True, exist_ok=True)
            (directory / 'logs').mkdir(exist_ok=True)
            with (directory / 'logs/worker.log').open('w', encoding='utf-8') as log:
                group = OwnedProcess(self.command, stderr=log, cwd=PROJECT_ROOT)
                process = group.process
                messages, reader_done = Queue(), threading.Event()

                def read_output():
                    try:
                        while True:
                            line = process.stdout.readline(1024 * 1024)
                            if not line:
                                break
                            try:
                                if not line.endswith('\n'):
                                    raise ValueError('Worker event exceeds 1 MiB or is incomplete')
                                packet = json.loads(line)
                                if not isinstance(packet, dict):
                                    raise ValueError('Worker event must be an object')
                            except (ValueError, TypeError) as exc:
                                packet = dict(type='error', error=ToolError('WORKER_PROTOCOL_ERROR', str(exc)).record())
                            messages.put(packet)
                    finally:
                        reader_done.set()

                reader = threading.Thread(target=read_output, daemon=True)
                reader.start()
                request = json.loads((directory / 'request.json').read_text(encoding='utf-8'))
                process.stdin.write(json.dumps(dict(kind=state['kind'], request=request,
                                                    output_dir=str(output)), ensure_ascii=False) + '\n')
                process.stdin.flush()
                process.stdin.close()
                deadline = started + self.settings.timeouts[state['kind']]
                while True:
                    with self.condition:
                        cancelled = state['status'] == 'CANCEL_REQUESTED'
                    if cancelled:
                        group.terminate()
                        break
                    if time.monotonic() >= deadline:
                        raise ToolError('JOB_TIMEOUT', 'Worker exceeded the configured timeout', True)
                    try:
                        packet = messages.get(timeout=0.05)
                    except Empty:
                        if reader_done.is_set() and process.poll() is not None:
                            break
                        continue
                    if packet.get('type') == 'progress':
                        self._event(state, packet)
                    elif packet.get('type') == 'result':
                        result = packet.get('data')
                    elif packet.get('type') == 'error':
                        raw = packet.get('error') or {}
                        error = ToolError(raw.get('code', 'WORKER_FAILED'), raw.get('message', 'Worker failed'),
                                          raw.get('retryable', False), raw.get('required_information')).record()
                if not cancelled and (process.wait(timeout=5) != 0 or not isinstance(result, dict)) and error is None:
                    error = ToolError('WORKER_FAILED', 'Worker exited without a successful result').record()
        except OSError:
            raise
        except Exception as exc:
            error = (exc if isinstance(exc, ToolError) else ToolError('WORKER_FAILED', str(exc))).record()
        finally:
            if group is not None:
                try:
                    group.close()
                except Exception as exc:
                    raise ToolError('WORKER_CLEANUP_FAILED', str(exc), True) from exc
        try:
            artifacts = register_artifacts(output)
        except Exception as exc:
            artifacts = []
            error = (exc if isinstance(exc, ToolError) else ToolError('ARTIFACT_INVALID', str(exc))).record()
        with self.condition:
            cancelled = cancelled or state['status'] == 'CANCEL_REQUESTED'
            final = dict(state, status='CANCELLED' if cancelled else 'FAILED' if error else 'SUCCEEDED',
                         error=None if cancelled else error, result=None if cancelled or error else result,
                         artifacts=artifacts, elapsed_seconds=round(time.monotonic() - started, 3))
            atomic_json(directory / 'artifacts.json', artifacts)
            self._save(final)
            state.update(final)

    def close(self):
        with self.condition:
            if self.closed:
                return
            self.stopping = True
            for job_id in list(self.states):
                self.cancel(job_id)
            self.condition.notify_all()
        self.thread.join(timeout=15)
        if self.thread.is_alive():
            raise ToolError('SHUTDOWN_FAILED', 'Worker did not stop; state lock retained')
        self.owner.close()
        self.closed = True
