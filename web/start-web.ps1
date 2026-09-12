[CmdletBinding()]
param(
    [switch]$SkipInstall,
    [switch]$Production,
    [string]$Python = '',
    [ValidateSet('qwen3:0.6b','qwen3:1.7b','qwen3:4b','qwen3:8b')]
    [string]$Model = 'qwen3:4b'
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path $PSScriptRoot -Parent
$projectRoot = Join-Path $repoRoot 'project'
$env:CAD2GIS_LOCAL_MODEL = $Model
if (-not (Get-Command node -ErrorAction SilentlyContinue)) {
    throw 'Install Node.js LTS (22.12 or newer), then reopen PowerShell.'
}
$pnpmCommand = Get-Command pnpm.cmd -ErrorAction SilentlyContinue
if (-not $pnpmCommand) { $pnpmCommand = Get-Command pnpm -ErrorAction SilentlyContinue }
if (-not $pnpmCommand) { throw 'Run: npm.cmd install --global pnpm@10 ; then reopen PowerShell.' }
$pnpmPath = $pnpmCommand.Source
if (-not $Python) {
    $venvPython = Join-Path $repoRoot '.venv\Scripts\python.exe'
    $Python = if (Test-Path -LiteralPath $venvPython) { $venvPython } else { (Get-Command python -ErrorAction Stop).Source }
}
& $Python -c 'import fastapi, uvicorn, ezdxf, geopandas, scipy, multipart'
if ($LASTEXITCODE -ne 0) { throw 'Install Python dependencies using the README before starting the website.' }

Push-Location -LiteralPath $PSScriptRoot
try {
    if (-not $SkipInstall) {
        & $pnpmPath install --frozen-lockfile
        if ($LASTEXITCODE -ne 0) { throw 'Frontend dependency installation failed.' }
    }
    if ($Production) {
        & $pnpmPath build
        if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed.' }
    }
    $health = $null
    try { $health = Invoke-RestMethod 'http://127.0.0.1:8000/health' -TimeoutSec 2 } catch {}
    if ($health -and $health.service -ne 'cad2gis') { throw 'Port 8000 belongs to another service. Stop it before starting FiberWeave.' }
    if (-not $health) {
        $logs = Join-Path $projectRoot 'data\temp\web-runtime'
        New-Item -ItemType Directory -Path $logs -Force | Out-Null
        $env:PYTHONIOENCODING = 'utf-8'
        $env:PYTHONPATH = $projectRoot
        $apiProcess = Start-Process -FilePath $Python -ArgumentList '-m','services.conversion_api' -WorkingDirectory $projectRoot -WindowStyle Hidden -RedirectStandardOutput (Join-Path $logs 'api.log') -RedirectStandardError (Join-Path $logs 'api-error.log') -PassThru
        $ready = $false
        for ($attempt = 0; $attempt -lt 30; $attempt++) {
            Start-Sleep -Seconds 1
            if ($apiProcess.HasExited) { break }
            try {
                $health = Invoke-RestMethod 'http://127.0.0.1:8000/health' -TimeoutSec 1
                if ($health.service -eq 'cad2gis') { $ready = $true; break }
            } catch {}
        }
        if (-not $ready) { throw "API startup failed. Read $logs\api-error.log" }
    }
    if ($Production) {
        Write-Host 'FiberWeave is ready: http://127.0.0.1:8000/' -ForegroundColor Green
    } else {
        Write-Host 'Development website: http://127.0.0.1:5173/' -ForegroundColor Green
        & $pnpmPath dev
        if ($LASTEXITCODE -ne 0) { throw 'Development server exited with an error.' }
    }
} finally { Pop-Location }
