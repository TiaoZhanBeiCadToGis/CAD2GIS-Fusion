[CmdletBinding()]
param(
    [switch]$Probe,
    [ValidateSet('qwen3:0.6b','qwen3:1.7b','qwen3:4b','qwen3:8b')]
    [string]$Model = 'qwen3:4b',
    [string]$Python = ''
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path $PSScriptRoot -Parent
$repoRoot = Split-Path $projectRoot -Parent

if (-not $Python) {
    $candidates = @(
        (Join-Path $projectRoot '.venv\Scripts\python.exe'),
        (Join-Path $repoRoot '.venv\Scripts\python.exe')
    )
    $worktreeParent = Split-Path $repoRoot -Parent
    if ((Split-Path $worktreeParent -Leaf) -eq '.worktrees') {
        $mainRoot = Split-Path $worktreeParent -Parent
        $candidates += Join-Path $mainRoot 'project\.venv\Scripts\python.exe'
        $candidates += Join-Path $mainRoot '.venv\Scripts\python.exe'
    }
    $Python = $candidates | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
    if (-not $Python) {
        $command = Get-Command python -ErrorAction SilentlyContinue
        if ($command) { $Python = $command.Source }
    }
}
if (-not $Python) { throw 'Python was not found.' }

$previousPythonPath = $env:PYTHONPATH
try {
    $env:PYTHONPATH = $projectRoot
    $arguments = @('-m', 'cad2gis.runtime_status', '--repo-root', $repoRoot, '--model', $Model)
    if ($Probe) { $arguments += '--probe' }
    & $Python @arguments
    exit $LASTEXITCODE
}
finally {
    $env:PYTHONPATH = $previousPythonPath
}
