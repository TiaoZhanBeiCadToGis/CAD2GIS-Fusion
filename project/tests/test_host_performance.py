"""Host performance policy must not alter conversion or global OS policy."""
import os
from pathlib import Path
import subprocess
import sys

import pytest

from services import host_performance


def test_unsupported_platform_does_not_call_windows(monkeypatch):
    monkeypatch.setattr(host_performance.sys, "platform", "linux")
    monkeypatch.setattr(host_performance, "_request_windows_high_qos", lambda: pytest.fail("Windows call"))
    assert host_performance.enable_interactive_performance() is False


def test_restricted_os_is_nonfatal(monkeypatch):
    monkeypatch.setattr(host_performance.sys, "platform", "win32")
    def denied():
        raise OSError("access denied")
    monkeypatch.setattr(host_performance, "_request_windows_high_qos", denied)
    assert host_performance.enable_interactive_performance() is False


@pytest.mark.skipif(sys.platform != "win32", reason="Windows process QoS")
def test_native_policy_is_process_local_and_keeps_priority():
    # Use a disposable child so the test does not change the test runner policy.
    script = '''
import ctypes
from ctypes import wintypes as w
from services.host_performance import enable_interactive_performance
k=ctypes.WinDLL("kernel32",use_last_error=True)
k.GetCurrentProcess.restype=w.HANDLE
k.GetPriorityClass.argtypes=[w.HANDLE]
k.GetProcessInformation.argtypes=[w.HANDLE,ctypes.c_int,ctypes.c_void_p,w.DWORD]
class State(ctypes.Structure):
    _fields_=[("version",w.DWORD),("control",w.DWORD),("state",w.DWORD)]
h=k.GetCurrentProcess();before=State(1,0,0)
assert k.GetProcessInformation(h,4,ctypes.byref(before),ctypes.sizeof(before))
priority=k.GetPriorityClass(h)
assert enable_interactive_performance()
assert enable_interactive_performance()
after=State(1,0,0)
assert k.GetProcessInformation(h,4,ctypes.byref(after),ctypes.sizeof(after))
assert after.control & 1 and not after.state & 1
assert after.control & ~1 == before.control & ~1
assert after.state & ~1 == before.state & ~1
assert k.GetPriorityClass(h)==priority
'''
    root=Path(__file__).resolve().parents[1]
    subprocess.run([sys.executable,"-c",script],cwd=root,
                   env={**os.environ,"PYTHONPATH":str(root)},check=True)
