from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import shutil
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
import zipfile
from urllib.request import urlopen

import pytest


REPO_ROOT = Path(__file__).resolve().parents[2]
LAUNCHER = REPO_ROOT / "web" / "open-fiberweave.ps1"


def _portable_script(tmp_path, relative, *arguments):
    destination = tmp_path / relative
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(REPO_ROOT / relative, destination)
    env = os.environ.copy()
    windows_root = os.environ["SystemRoot"]
    env["PATH"] = str(Path(windows_root) / "System32")
    return subprocess.run(
        [str(Path(windows_root) / "System32/WindowsPowerShell/v1.0/powershell.exe"),
         "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(destination), *arguments],
        capture_output=True, text=True, encoding="utf-8", env=env, timeout=60,
    )


@pytest.mark.skipif(os.name != "nt", reason="Windows launcher")
def test_prebuilt_website_requires_no_node_on_path(tmp_path):
    (tmp_path / "web/dist").mkdir(parents=True)
    (tmp_path / "web/dist/index.html").write_text("<!doctype html><title>release</title>")
    result = _portable_script(tmp_path, "web/start-web.ps1", "-Production", "-ValidateOnly",
                              "-Python", sys.executable)
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["frontend_mode"] == "PREBUILT"
    assert payload["node_required"] is False


@pytest.mark.skipif(os.name != "nt", reason="Windows PowerShell 5.1 regression")
def test_health_workspace_decodes_utf8_without_charset(tmp_path):
    release = tmp_path / "网站 迁移" / "FiberWeave"
    (release / "web/dist").mkdir(parents=True)
    (release / "web/dist/index.html").write_text("<!doctype html><title>release</title>")
    workspace = str(release)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps({"service": "cad2gis", "workspace": workspace}, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        # Redirect only the health URL so this regression never touches the user's server.
        script = (REPO_ROOT / "web/start-web.ps1").read_text(encoding="utf-8-sig")
        script = script.replace("http://127.0.0.1:8000/health", f"http://127.0.0.1:{server.server_port}/health")
        target = release / "web/start-web.ps1"
        target.write_text(script, encoding="utf-8-sig")
        result = subprocess.run(
            [str(Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"),
             "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(target),
             "-Production", "-Python", sys.executable],
            capture_output=True, text=True, encoding="utf-8", timeout=45,
        )
        assert result.returncode == 0, result.stderr
        assert "FiberWeave is ready" in result.stdout
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=2)


@pytest.mark.skipif(os.name != "nt", reason="Windows launcher")
def test_source_checkout_missing_node_reports_build_prerequisite(tmp_path):
    result = _portable_script(tmp_path, "web/start-web.ps1", "-Production", "-ValidateOnly",
                              "-Python", sys.executable)
    assert result.returncode != 0
    assert "Node.js" in result.stderr
    assert "web/dist" in result.stderr


@pytest.mark.skipif(os.name != "nt", reason="Windows launcher")
def test_root_launcher_forwards_options_without_injecting_private_runtime(tmp_path):
    (tmp_path / "web").mkdir()
    (tmp_path / "web/open-fiberweave.ps1").write_text(
        'param([string]$Python, [switch]$ValidateOnly, [switch]$NoBrowser, '
        '[switch]$RequireAI, [switch]$SkipModelProbe, [switch]$Silent, '
        '[switch]$Rebuild, [switch]$InstallDependencies, [string]$Model)\n'
        '[ordered]@{ python=$Python; validate=[bool]$ValidateOnly; path=$env:PATH } '
        '| ConvertTo-Json -Compress\n', encoding="utf-8")
    result = _portable_script(tmp_path, "Start-FiberWeave.ps1", "-ValidateOnly", "-Python", sys.executable)
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["python"] == sys.executable
    assert payload["validate"] is True
    assert payload["path"] == str(Path(os.environ["SystemRoot"]) / "System32")


@pytest.mark.skipif(os.name != "nt", reason="Windows launcher")
def test_first_run_bootstraps_missing_python_dependencies(tmp_path):
    release = tmp_path / "Release with spaces 中文"
    (release / "web").mkdir(parents=True)
    (release / "project/scripts").mkdir(parents=True)
    (release / "project/requirements.txt").write_text("# bootstrap test\n")
    shutil.copy2(REPO_ROOT / "project/scripts/setup-local-runtime.ps1", release / "project/scripts")
    (release / "project/scripts/start-local-model.ps1").write_text("throw 'Model must not be called'\n")
    (release / "web/start-web.ps1").write_text(
        'param([switch]$Production, [string]$Python, [string]$Model, [switch]$Rebuild)\n'
        '$Python | Set-Content -LiteralPath (Join-Path $PSScriptRoot "selected-python.txt") -Encoding UTF8\n')
    seed = tmp_path / "seed"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(seed)], check=True)
    result = _portable_script(release, "web/open-fiberweave.ps1", "-NoBrowser", "-Silent",
                              "-SkipModelProbe", "-Python", str(seed / "Scripts/python.exe"))
    assert result.returncode == 0, result.stderr
    assert (release / ".venv/pyvenv.cfg").is_file()
    selected = (release / "web/selected-python.txt").read_text(encoding="utf-8-sig").strip()
    assert Path(selected) == release / ".venv/Scripts/python.exe"


@pytest.mark.skipif(os.name != "nt", reason="Windows launcher")
def test_root_launcher_preserves_child_failure_exit_code(tmp_path):
    (tmp_path / "web").mkdir()
    (tmp_path / "web/open-fiberweave.ps1").write_text('param([switch]$Silent)\nexit 7\n')
    result = _portable_script(tmp_path, "Start-FiberWeave.ps1")
    assert result.returncode == 7


def _release_archive_fixture(tmp_path, entries):
    (tmp_path / "web").mkdir()
    (tmp_path / "web/open-fiberweave.ps1").write_text(
        'param([switch]$Silent, [switch]$Rebuild)\n'
        '$true | Set-Content -LiteralPath (Join-Path $PSScriptRoot "launched.txt")\n')
    (tmp_path / "releases").mkdir()
    with zipfile.ZipFile(tmp_path / "releases/FiberWeave-Web.zip", "w") as archive:
        for name, content in entries.items():
            archive.writestr(name, content)


@pytest.mark.skipif(os.name != "nt", reason="Windows launcher")
def test_root_restores_only_prebuilt_web_from_bundled_release(tmp_path):
    _release_archive_fixture(tmp_path, {
        "FiberWeave/web/dist/index.html": "<html>release</html>",
        "FiberWeave/web/dist/assets/main.js": "console.log('release')",
        "FiberWeave/web/dist/assets/中文.js": "unicode asset",
        "FiberWeave/project/services/conversion_api.py": "must not extract",
        "FiberWeave/Start-FiberWeave.ps1": "must not overwrite",
    })
    result = _portable_script(tmp_path, "Start-FiberWeave.ps1")
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "web/dist/index.html").read_text() == "<html>release</html>"
    assert (tmp_path / "web/dist/assets/main.js").read_text() == "console.log('release')"
    assert (tmp_path / "web/dist/assets/中文.js").read_text() == "unicode asset"
    assert not (tmp_path / "project/services/conversion_api.py").exists()
    assert (tmp_path / "web/launched.txt").is_file()


@pytest.mark.skipif(os.name != "nt", reason="Windows launcher")
@pytest.mark.parametrize("unsafe", ["../escaped.txt", "assets/../../escaped.txt", "C:/escaped.txt", "index.html:stream"])
def test_root_rejects_archive_traversal_before_writing(tmp_path, unsafe):
    _release_archive_fixture(tmp_path, {
        "FiberWeave/web/dist/index.html": "valid but must not write",
        f"FiberWeave/web/dist/{unsafe}": "unsafe",
    })
    result = _portable_script(tmp_path, "Start-FiberWeave.ps1")
    assert result.returncode != 0
    assert not (tmp_path / "web/dist/index.html").exists()
    assert not (tmp_path / "web/escaped.txt").exists()
    assert not (tmp_path / "web/launched.txt").exists()
    assert "Unsafe" in result.stderr


@pytest.mark.skipif(os.name != "nt", reason="Windows launcher")
def test_root_explicit_rebuild_bypasses_bundled_release(tmp_path):
    _release_archive_fixture(tmp_path, {"FiberWeave/web/dist/index.html": "release"})
    result = _portable_script(tmp_path, "Start-FiberWeave.ps1", "-Rebuild")
    assert result.returncode == 0, result.stderr
    assert not (tmp_path / "web/dist/index.html").exists()
    assert (tmp_path / "web/launched.txt").is_file()


@pytest.mark.skipif(os.name != "nt", reason="Windows launcher")
def test_root_rejects_release_without_index(tmp_path):
    _release_archive_fixture(tmp_path, {"FiberWeave/web/dist/assets/main.js": "asset"})
    result = _portable_script(tmp_path, "Start-FiberWeave.ps1")
    assert result.returncode != 0
    assert "index.html" in result.stderr
    assert not (tmp_path / "web/launched.txt").exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows launcher")
def test_root_reports_corrupt_bundled_archive_in_error_log(tmp_path):
    _release_archive_fixture(tmp_path, {})
    (tmp_path / "releases/FiberWeave-Web.zip").write_bytes(b"not a zip archive")
    result = _portable_script(tmp_path, "Start-FiberWeave.ps1")
    assert result.returncode != 0
    assert "Download a fresh FiberWeave-Web.zip" in result.stderr
    assert (tmp_path / "project/data/temp/web-runtime/launcher-error.log").is_file()
    assert not (tmp_path / "web/launched.txt").exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows desktop launcher")
def test_launcher_validate_only_resolves_runtime_without_starting_server():
    result = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(LAUNCHER),
            "-ValidateOnly",
            "-Python",
            sys.executable,
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )

    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert Path(payload["repo_root"]).resolve() == REPO_ROOT
    assert Path(payload["python"]).resolve() == Path(sys.executable).resolve()
    assert Path(payload["start_script"]).resolve() == REPO_ROOT / "web" / "start-web.ps1"
    assert payload["url"] == "http://127.0.0.1:8000/"
    assert payload["model"] == "qwen3:4b"
    assert Path(payload["model_start_script"]).resolve() == (
        REPO_ROOT / "project" / "scripts" / "start-local-model.ps1"
    )
    assert payload["health_urls"] == [
        "http://127.0.0.1:8000/health",
        "http://127.0.0.1:8000/api/agent/status",
    ]
    assert payload['agent_mode'] == 'SERVER'


@pytest.mark.skipif(
    os.name != "nt" or not (REPO_ROOT / "web" / "dist" / "index.html").is_file(),
    reason="Windows launcher integration requires a prebuilt website",
)
def test_launcher_starts_production_preview_without_opening_browser():
    runtime_dir = REPO_ROOT / "project" / "data" / "temp" / "web-runtime"
    runtime_dir.mkdir(parents=True, exist_ok=True)
    stale_error_log = runtime_dir / "launcher-error.log"
    stale_error_log.write_text("stale failure", encoding="utf-8")
    env = os.environ.copy()
    env["PATH"] = str(Path(os.environ["SystemRoot"]) / "System32")

    result = subprocess.run(
        [
            str(Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"),
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(LAUNCHER),
            "-NoBrowser",
            "-Silent",
            "-SkipModelProbe",
            "-Python",
            sys.executable,
        ],
        cwd=REPO_ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=90,
        check=False,
        env=env,
    )

    assert result.returncode == 0
    with urlopen("http://127.0.0.1:8000/health", timeout=3) as response:
        health = json.loads(response.read().decode("utf-8"))
    assert health["service"] == "cad2gis"
    with urlopen("http://127.0.0.1:8000/", timeout=3) as response:
        assert b'<div id="root">' in response.read()
    assert not stale_error_log.exists()


@pytest.mark.skipif(os.name != 'nt', reason='Windows stale-backend regression')
@pytest.mark.parametrize('current', [False, True])
def test_launcher_never_reuses_stale_same_workspace_backend(tmp_path, current):
    import hashlib
    (tmp_path / 'web/dist').mkdir(parents=True)
    (tmp_path / 'web/dist/index.html').write_text('<title>release</title>')
    parts = []
    for name in ('services/conversion_api.py', 'cad2gis/managed_agent.py', 'cad2gis/api_models.py',
                 'services/gallery_api.py', 'cad2gis/deliverable_gallery.py', 'services/backend_lifecycle.py'):
        target = tmp_path / 'project' / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(name.encode('ascii'))
        parts.append(hashlib.sha256(target.read_bytes()).hexdigest())
    revision = hashlib.sha256(':'.join(parts).encode('ascii')).hexdigest()
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps({'service':'cad2gis', 'workspace':str(tmp_path), 'backend_revision':revision if current else 'old-process'}).encode()
            self.send_response(200)
            self.send_header('Content-Length',str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        def log_message(self,*args): pass
    server = ThreadingHTTPServer(('127.0.0.1',0),Handler)
    thread = threading.Thread(target=server.serve_forever,daemon=True)
    thread.start()
    try:
        script = (REPO_ROOT / 'web/start-web.ps1').read_text(encoding='utf-8-sig')
        script = script.replace('http://127.0.0.1:8000/health',f'http://127.0.0.1:{server.server_port}/health')
        target = tmp_path / 'web/start-web.ps1'
        target.write_text(script,encoding='utf-8-sig')
        result = subprocess.run(['powershell','-NoProfile','-ExecutionPolicy','Bypass','-File',str(target),'-Production','-Python',sys.executable], capture_output=True,text=True,encoding='utf-8',timeout=45)
        if current:
            assert result.returncode == 0, result.stderr
            assert 'FiberWeave is ready' in result.stdout
        else:
            assert result.returncode != 0
            assert 'outdated' in result.stderr
            assert 'FiberWeave is ready' not in result.stdout
    finally:
        server.shutdown(); server.server_close(); thread.join(timeout=2)
