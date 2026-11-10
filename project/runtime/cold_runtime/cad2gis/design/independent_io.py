"""Audited Python I/O boundary for the controlled offline generation worker.

This is not an OS sandbox against hostile native code. The worker uses JSON
facts, domain algorithms and runtime libraries only; no GDAL source readers,
subprocesses, network clients or historical artifact adapters run inside it.
"""
import os
from pathlib import Path
import sys


def _within(path, root):
    return path == root or root in path.parents


class GenerationIOGuard:
    def __init__(self, *, inputs, output, code_root):
        self.inputs = {Path(p).resolve() for p in inputs}
        self.output = Path(output).resolve()
        self.code = Path(code_root).resolve()
        self.runtime = {Path(sys.prefix).resolve(), Path(sys.base_prefix).resolve()}
        self.reads = set(); self.writes = set(); self.denied = []; self.active = False

    def _event(self, event, args):
        if not self.active:
            return
        if event.startswith('socket.') or event in {'subprocess.Popen', 'os.system', 'os.startfile'}:
            self.denied.append({'event': event})
            raise PermissionError('GENERATION_EXTERNAL_IO_DENIED:' + event)
        if event not in {'open', 'os.listdir', 'os.scandir'}:
            return
        if not args or isinstance(args[0], int):
            return
        path = Path(os.fsdecode(args[0])).resolve()
        write = False
        if event == 'open':
            mode = args[1] if len(args) > 1 else None
            flags = args[2] if len(args) > 2 else 0
            write = ((isinstance(mode, str) and any(c in mode for c in 'wax+')) or
                     bool(flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND)))
        output = _within(path, self.output)
        if write:
            allowed = output
        else:
            code = _within(path, self.code) and not _within(path, self.code/'data')
            # A venv nested inside the original project does not grant access to
            # its parent project's data/output tree.
            allowed = output or path in self.inputs or code or any(_within(path, r) for r in self.runtime)
        if not allowed:
            self.denied.append(dict(event=event, path=str(path), write=write))
            raise PermissionError(('GENERATION_WRITE_DENIED:' if write else 'GENERATION_READ_DENIED:') + str(path))
        (self.writes if write else self.reads).add(str(path))

    def __enter__(self):
        sys.addaudithook(self._event); self.active = True
        return self

    def __exit__(self, *_):
        self.active = False

    def report(self):
        return dict(reads=sorted(self.reads), writes=sorted(self.writes), denied=list(self.denied),
                    scope='CONTROLLED_PYTHON_WORKER_ALLOWLIST_NOT_HOSTILE_NATIVE_OS_SANDBOX')
