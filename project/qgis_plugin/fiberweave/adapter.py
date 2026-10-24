"""Pure-Python adapter between QGIS and the CAD2GIS worker protocol."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
from typing import Callable, Optional

from .bootstrap import resolve_engine_root


ProgressCallback = Optional[Callable[[str], None]]
CancellationCheck = Optional[Callable[[], bool]]


class WorkerError(RuntimeError):
    pass


class WorkerCancelled(WorkerError):
    pass


@dataclass(frozen=True)
class PluginConversionRequest:
    input_path: str
    output_dir: str
    output_format: str = "gpkg"
    python_executable: str = sys.executable
    engine_root: Optional[str] = None
    semantic_profile: Optional[str] = None
    project_profile: Optional[str] = None
    code_manifest: Optional[str] = None
    source_epsg: Optional[int] = None
    target_epsg: Optional[int] = None
    enable_llm: bool = False
    llm_model: Optional[str] = None
    llm_provider: str = "ollama"
    llm_base_url: Optional[str] = None
    llm_api_key: Optional[str] = field(default=None, repr=False)
    keep_legend: bool = False


def build_worker_command(request: PluginConversionRequest) -> tuple[list[str], Path]:
    engine_root = resolve_engine_root(request.engine_root)
    python_executable = Path(request.python_executable).expanduser().resolve()
    if not python_executable.is_file():
        raise WorkerError(f"Python 解释器不存在: {python_executable}")
    command = [
        str(python_executable), "-m", "services.worker_cli",
        "--input", str(Path(request.input_path).expanduser().resolve()),
        "--output-dir", str(Path(request.output_dir).expanduser().resolve()),
        "--format", request.output_format,
        "--config-dir", str(engine_root / "config"),
    ]
    for flag, value in (
        ("--semantic-profile", request.semantic_profile),
        ("--project-profile", request.project_profile),
        ("--code-manifest", request.code_manifest),
        ("--source-epsg", request.source_epsg),
        ("--target-epsg", request.target_epsg),
        ("--llm-model", request.llm_model),
        ("--llm-provider", request.llm_provider),
        ("--llm-base-url", request.llm_base_url),
    ):
        if value not in (None, ""):
            command.extend([flag, str(value)])
    if request.enable_llm:
        command.append("--enable-llm")
    if request.keep_legend:
        command.append("--keep-legend")
    return command, engine_root


class WorkerBackend:
    """Run CAD2GIS in an isolated process and consume JSON-lines events."""

    def run(
        self,
        request: PluginConversionRequest,
        on_progress: ProgressCallback = None,
        is_cancelled: CancellationCheck = None,
    ) -> dict:
        command, engine_root = build_worker_command(request)
        environment = os.environ.copy()
        existing = environment.get("PYTHONPATH", "")
        vendor_dir = engine_root / "vendor"
        environment["PYTHONPATH"] = os.pathsep.join(
            part for part in (
                str(vendor_dir) if vendor_dir.is_dir() else "",
                str(engine_root),
                existing,
            ) if part
        )
        environment["PYTHONIOENCODING"] = "utf-8"
        if request.llm_api_key:
            environment["FIBERWEAVE_LLM_API_KEY"] = request.llm_api_key
        creationflags = (
            subprocess.CREATE_NO_WINDOW
            if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW") else 0
        )
        process = subprocess.Popen(
            command,
            cwd=str(engine_root),
            env=environment,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            creationflags=creationflags,
        )
        lines: queue.Queue[str | None] = queue.Queue()

        def read_output() -> None:
            assert process.stdout is not None
            for line in process.stdout:
                lines.put(line.rstrip("\r\n"))
            lines.put(None)

        reader = threading.Thread(target=read_output, daemon=True)
        reader.start()
        result = None
        error_message = None
        diagnostics = []
        stream_closed = False
        while not stream_closed:
            if is_cancelled and is_cancelled():
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                if process.stdout is not None:
                    process.stdout.close()
                raise WorkerCancelled("转换已由用户取消")
            try:
                line = lines.get(timeout=0.15)
            except queue.Empty:
                if process.poll() is not None and not reader.is_alive():
                    break
                continue
            if line is None:
                stream_closed = True
                continue
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                diagnostics.append(line)
                if on_progress:
                    on_progress(line)
                continue
            event_type = event.get("type")
            if event_type == "progress":
                if on_progress:
                    on_progress(str(event.get("message") or ""))
            elif event_type == "result":
                result = event.get("payload")
            elif event_type == "error":
                error_message = str(event.get("message") or "worker error")

        return_code = process.wait()
        reader.join(timeout=1.0)
        if process.stdout is not None:
            process.stdout.close()
        if return_code != 0 or result is None:
            detail = error_message or "\n".join(diagnostics[-10:])
            raise WorkerError(
                f"CAD2GIS worker 失败（退出码 {return_code}）"
                + (f": {detail}" if detail else "")
            )
        return result
