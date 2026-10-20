"""Own a worker process tree without touching unrelated CAD/GIS applications."""
import os
from pathlib import Path
import signal
import subprocess

from .contracts import ToolError


class RootLock:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.stream = path.open('a+b')
        self.stream.seek(0, 2)
        if self.stream.tell() == 0:
            self.stream.write(b'0')
            self.stream.flush()
        self.stream.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(self.stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            self.stream.close()
            raise ToolError('STATE_ROOT_BUSY', 'This state directory is already in use') from exc

    def close(self):
        self.stream.close()


class OwnedProcess:
    """Worker must wait for stdin before launching any descendants."""
    def __init__(self, command, *, stderr, cwd: Path):
        self.job = None
        options = dict(stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr,
                       text=True, encoding='utf-8', errors='replace', cwd=cwd,
                       env={**os.environ, 'PYTHONUTF8': '1', 'PYTHONIOENCODING': 'utf-8'})
        if os.name == 'nt':
            import win32job
            self.job = win32job.CreateJobObject(None, '')
            limits = win32job.QueryInformationJobObject(self.job, win32job.JobObjectExtendedLimitInformation)
            limits['BasicLimitInformation']['LimitFlags'] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            win32job.SetInformationJobObject(self.job, win32job.JobObjectExtendedLimitInformation, limits)
            options['creationflags'] = subprocess.CREATE_NO_WINDOW
        else:
            options['start_new_session'] = True
        try:
            self.process = subprocess.Popen(command, **options)
            if self.job is not None:
                import win32api
                import win32con
                handle = win32api.OpenProcess(win32con.PROCESS_SET_QUOTA | win32con.PROCESS_TERMINATE,
                                             False, self.process.pid)
                try:
                    win32job.AssignProcessToJobObject(self.job, handle)
                finally:
                    handle.Close()
        except Exception:
            if hasattr(self, 'process'):
                self.process.kill()
                self.process.wait()
            if self.job is not None:
                self.job.Close()
            raise

    def terminate(self):
        if self.job is not None:
            import win32job
            win32job.TerminateJobObject(self.job, 1)
        else:
            try:
                os.killpg(self.process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

    def close(self):
        self.terminate()
        self.process.wait(timeout=10)
        for stream in (self.process.stdin, self.process.stdout):
            if stream and not stream.closed:
                stream.close()
        if self.job is not None:
            self.job.Close()
            self.job = None
