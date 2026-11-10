"""Small cross-process lock used by durable assisted-design journals."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import tempfile
import threading
import time


class InterprocessLockError(RuntimeError):
    """A shared design resource could not be locked within its time budget."""


_LOCAL_LOCKS: dict[str, threading.Lock] = {}
_LOCAL_LOCKS_GUARD = threading.Lock()


def _lock_key(path: str | Path) -> str:
    normalized = os.path.normcase(str(Path(path).resolve(strict=False)))
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


@contextmanager
def _operating_system_lock(stream, *, timeout_seconds: float) -> Iterator[None]:
    deadline = time.monotonic() + timeout_seconds
    stream.seek(0, os.SEEK_END)
    if stream.tell() == 0:
        stream.write(b"\0")
        stream.flush()
    stream.seek(0)
    if os.name == "nt":
        import msvcrt

        while True:
            try:
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError as exc:
                if time.monotonic() >= deadline:
                    raise InterprocessLockError("shared design lock timed out") from exc
                time.sleep(0.05)
        try:
            yield
        finally:
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        return

    import fcntl

    while True:
        try:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError as exc:
            if time.monotonic() >= deadline:
                raise InterprocessLockError("shared design lock timed out") from exc
            time.sleep(0.05)
    try:
        yield
    finally:
        fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


@contextmanager
def interprocess_lock(
    resource: str | Path,
    *,
    timeout_seconds: float = 10.0,
) -> Iterator[None]:
    """Serialize threads and processes by a stable, non-secret resource path."""

    if timeout_seconds <= 0:
        raise ValueError("timeout_seconds must be positive")
    deadline = time.monotonic() + timeout_seconds
    key = _lock_key(resource)
    with _LOCAL_LOCKS_GUARD:
        local_lock = _LOCAL_LOCKS.setdefault(key, threading.Lock())
    if not local_lock.acquire(timeout=timeout_seconds):
        raise InterprocessLockError("shared design lock timed out")
    lock_root = Path(tempfile.gettempdir()) / "cad2gis-design-locks"
    try:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise InterprocessLockError("shared design lock timed out")
        lock_root.mkdir(parents=True, exist_ok=True)
        lock_path = lock_root / f"{key}.lock"
        with lock_path.open("a+b") as stream:
            with _operating_system_lock(stream, timeout_seconds=remaining):
                yield
    finally:
        local_lock.release()


__all__ = ["InterprocessLockError", "interprocess_lock"]
