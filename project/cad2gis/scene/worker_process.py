"""Run an owned Python worker with bounded cancellation and cleanup."""

import os
import signal
import subprocess
import time
from pathlib import Path


def stop_worker(process):
    if process.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(
                [
                    str(
                        Path(os.environ.get("SystemRoot", "C:/Windows"))
                        / "System32"
                        / "taskkill.exe"
                    ),
                    "/PID",
                    str(process.pid),
                    "/T",
                    "/F",
                ],
                capture_output=True,
                timeout=5,
                check=False,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        else:
            os.killpg(process.pid, signal.SIGKILL)
    except (OSError, subprocess.TimeoutExpired):
        pass
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def run_worker(python, module, root, check):
    environment = os.environ.copy()
    environment.update(
        PYTHONUTF8="1",
        PYTHONDONTWRITEBYTECODE="1",
        PYTHONPATH=str(Path(__file__).resolve().parents[2]),
        TEMP=str(root / "worker_temp"),
        TMP=str(root / "worker_temp"),
    )
    (root / "worker_temp").mkdir()
    process = None
    try:
        check()
        with (root / "worker.log").open("wb") as log:
            process = subprocess.Popen(
                [str(python), "-m", module, str(root)],
                cwd=root,
                env=environment,
                stdout=log,
                stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                start_new_session=os.name != "nt",
            )
            while process.poll() is None:
                check()
                time.sleep(0.025)
            check()
            return process.returncode
    finally:
        if process is not None:
            stop_worker(process)
