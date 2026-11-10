"""Per-call scene cancellation, isolated across concurrent host sessions."""

from contextlib import contextmanager
from contextvars import ContextVar

from cad2gis.scene.service import check_cancelled

_CANCELLED = ContextVar("scene_command_cancelled", default=None)


def cancelled():
    callback = _CANCELLED.get()
    return callback() if callback is not None else False


def callback():
    """Capture on the caller thread before passing to a transport watchdog."""
    return _CANCELLED.get()


def check():
    check_cancelled(cancelled)


@contextmanager
def cancellation_scope(callback):
    token = _CANCELLED.set(callback)
    try:
        yield
    finally:
        _CANCELLED.reset(token)
