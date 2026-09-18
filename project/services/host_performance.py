"""Keep user-requested computation responsive in hidden Windows hosts.

Windows may infer a low QoS from an invisible launcher even at normal process
priority. Opt only this process into HighQoS; leave priority, affinity, global
power policy and timer-resolution settings unchanged.
"""
from __future__ import annotations

import logging
import sys

logger = logging.getLogger(__name__)


def _request_windows_high_qos() -> None:
    import ctypes
    from ctypes import wintypes

    class PowerThrottlingState(ctypes.Structure):
        _fields_ = [(name, wintypes.DWORD) for name in ("Version", "ControlMask", "StateMask")]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetCurrentProcess.argtypes = []
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    for name in ("GetProcessInformation", "SetProcessInformation"):
        function = getattr(kernel, name)
        function.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        function.restype = wintypes.BOOL
    process = kernel.GetCurrentProcess()
    state = PowerThrottlingState(1, 0, 0)
    # ProcessPowerThrottling = 4; EXECUTION_SPEED = 1 (Windows SDK).
    if not kernel.GetProcessInformation(process, 4, ctypes.byref(state), ctypes.sizeof(state)):
        raise ctypes.WinError(ctypes.get_last_error())
    state.ControlMask |= 1
    state.StateMask &= ~1
    if not kernel.SetProcessInformation(process, 4, ctypes.byref(state), ctypes.sizeof(state)):
        raise ctypes.WinError(ctypes.get_last_error())


def enable_interactive_performance() -> bool:
    """Best effort: an unsupported or restricted OS must still run conversions."""
    if sys.platform != "win32":
        return False
    try:
        _request_windows_high_qos()
    except (OSError, AttributeError) as exc:
        logger.warning("Windows interactive compute QoS unavailable; keeping OS policy: %s", exc)
        return False
    logger.info("Windows interactive compute QoS: HighQoS; process priority unchanged")
    return True
