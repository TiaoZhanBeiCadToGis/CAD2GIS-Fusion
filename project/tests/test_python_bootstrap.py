"""First-launch checks must not run an unverified runtime or install during probes."""
from pathlib import Path
import os
import subprocess

import pytest

SCRIPT = Path(__file__).parents[1] / 'scripts/ensure-python.ps1'
pytestmark = pytest.mark.skipif(os.name != 'nt', reason='Windows bootstrap')


def run_script(tmp_path, body):
    env = dict(os.environ, LOCALAPPDATA=str(tmp_path))
    wrapper = tmp_path / 'check.ps1'
    wrapper.write_text("$ErrorActionPreference = 'Stop'\n" + body, encoding='utf-8-sig')
    return subprocess.run(['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(wrapper)],
                          env=env, text=True, encoding='utf8', capture_output=True, timeout=30)


def test_check_only_does_not_download_or_create_runtime(tmp_path):
    result = run_script(tmp_path, f"& '{SCRIPT}' -CheckOnly")
    assert result.returncode != 0
    assert 'Start without -ValidateOnly' in result.stderr
    assert not (tmp_path / 'FiberWeave').exists()


def test_corrupt_download_is_rejected_before_extraction(tmp_path):
    result = run_script(tmp_path, "function Invoke-WebRequest { param($Uri,$OutFile,[switch]$UseBasicParsing,$TimeoutSec) "
                        "[IO.File]::WriteAllText($OutFile, 'untrusted bytes') }\n" + f"& '{SCRIPT}'")
    assert result.returncode != 0
    assert 'checksum verification failed' in result.stderr
    assert not (tmp_path / 'FiberWeave/Python313').exists()
