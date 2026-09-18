from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import threading
import time

import pytest

from cad2gis.design.locking import InterprocessLockError, interprocess_lock


def test_interprocess_lock_timeout_also_applies_to_local_owner(tmp_path):
    resource = tmp_path / "local-journal.json"
    locked = threading.Event()

    def own_lock():
        with interprocess_lock(resource):
            locked.set()
            time.sleep(1)

    owner = threading.Thread(target=own_lock)
    owner.start()
    try:
        assert locked.wait(timeout=2)
        started = time.monotonic()
        with pytest.raises(InterprocessLockError, match="timed out"):
            with interprocess_lock(resource, timeout_seconds=0.1):
                pass
        assert time.monotonic() - started < 0.5
    finally:
        owner.join(timeout=2)


def test_interprocess_lock_blocks_a_second_process_owner(tmp_path):
    resource = tmp_path / "review-journal.json"
    ready = tmp_path / "owner-ready"
    project_root = Path(__file__).resolve().parents[2]
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        filter(None, (str(project_root), environment.get("PYTHONPATH", "")))
    )
    script = (
        "import sys, time; "
        "from cad2gis.design.locking import interprocess_lock; "
        "lock = interprocess_lock(sys.argv[1]); "
        "lock.__enter__(); "
        "open(sys.argv[2], 'w').close(); "
        "time.sleep(10)"
    )
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    owner = subprocess.Popen(
        [sys.executable, "-c", script, str(resource), str(ready)],
        cwd=project_root,
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        creationflags=creationflags,
    )
    try:
        deadline = time.monotonic() + 5
        while not ready.is_file() and owner.poll() is None and time.monotonic() < deadline:
            time.sleep(0.02)
        if not ready.is_file():
            _stdout, stderr = owner.communicate(timeout=1)
            pytest.fail(f"lock owner did not start: {stderr}")
        with pytest.raises(InterprocessLockError, match="timed out"):
            with interprocess_lock(resource, timeout_seconds=0.1):
                pass
    finally:
        if owner.poll() is None:
            owner.terminate()
        try:
            owner.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            owner.kill()
            owner.communicate(timeout=5)

    with interprocess_lock(resource, timeout_seconds=0.5):
        pass
