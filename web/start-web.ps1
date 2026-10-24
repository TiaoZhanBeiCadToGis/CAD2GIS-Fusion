[CmdletBinding()]
param(
    [switch]$SkipInstall,
    [switch]$Production,
    [switch]$Rebuild,
    [switch]$ValidateOnly,
    [string]$Python = '',
    [ValidateSet('qwen3:0.6b','qwen3:1.7b','qwen3:4b','qwen3:8b')]
    [string]$Model = 'qwen3:4b'
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path $PSScriptRoot -Parent
$projectRoot = Join-Path $repoRoot 'project'
$env:CAD2GIS_LOCAL_MODEL = $Model

function Get-FiberWeaveHealth {
    param([int]$TimeoutSec = 2)
    # Windows PowerShell 5.1 guesses a legacy encoding when JSON has no charset.
    # Decode the response bytes as UTF-8 before comparing non-ASCII workspace paths.
    $response = Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:8000/health' -TimeoutSec $TimeoutSec
    $json = [System.Text.Encoding]::UTF8.GetString($response.RawContentStream.ToArray())
    return $json | ConvertFrom-Json
}

$usePrebuilt = $Production -and -not $Rebuild -and (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'dist\index.html') -PathType Leaf)
$pnpmPath = $null
if (-not $usePrebuilt) {
    if (-not (Get-Command node -ErrorAction SilentlyContinue)) {
        throw 'A web/dist build is required. Use the prebuilt FiberWeave-Web release, or install Node.js LTS (22.12 or newer) to build the source checkout.'
    }
    $pnpmCommand = Get-Command pnpm.cmd -ErrorAction SilentlyContinue
    if (-not $pnpmCommand) { $pnpmCommand = Get-Command pnpm -ErrorAction SilentlyContinue }
    if (-not $pnpmCommand) { throw 'Run: npm.cmd install --global pnpm@10 ; then reopen PowerShell. The prebuilt web/dist release does not need Node.js or pnpm.' }
    $pnpmPath = $pnpmCommand.Source
}
if (-not $Python) {
    $venvPython = Join-Path $repoRoot '.venv\Scripts\python.exe'
    $projectVenv = Join-Path $projectRoot '.venv\Scripts\python.exe'
    $Python = if (Test-Path -LiteralPath $venvPython) { $venvPython } elseif (Test-Path -LiteralPath $projectVenv) { $projectVenv } else { (Get-Command python -ErrorAction Stop).Source }
}
& $Python -c 'import fastapi, uvicorn, ezdxf, geopandas, scipy, multipart, pypdf, yaml, openai, dotenv, openpyxl'
if ($LASTEXITCODE -ne 0) { throw 'Install Python dependencies: powershell -NoProfile -ExecutionPolicy Bypass -File project/scripts/setup-local-runtime.ps1 -InstallPythonDependencies' }
if ($ValidateOnly) {
    [ordered]@{ python = $Python; frontend_mode = if ($usePrebuilt) { 'PREBUILT' } else { 'BUILD' }; node_required = -not $usePrebuilt } | ConvertTo-Json -Compress
    exit 0
}

Push-Location -LiteralPath $PSScriptRoot
try {
    if (-not $usePrebuilt -and -not $SkipInstall) {
        & $pnpmPath install --frozen-lockfile
        if ($LASTEXITCODE -ne 0) { throw 'Frontend dependency installation failed.' }
    }
    if ($Production -and -not $usePrebuilt) {
        & $pnpmPath build
        if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed.' }
    }
    $health = $null
    try { $health = Get-FiberWeaveHealth -TimeoutSec 2 } catch {}
    if ($health -and $health.service -ne 'cad2gis') { throw 'Port 8000 belongs to another service. Stop it before starting FiberWeave.' }
    if ($health -and (-not $health.PSObject.Properties['workspace'] -or $health.workspace -ne $repoRoot)) {
        throw 'Port 8000 is serving another checkout. Close its service before starting this project.'
    }
    if ($health -and (Test-Path -LiteralPath (Join-Path $projectRoot 'services\conversion_api.py'))) {
        $revisionFiles = @('services\conversion_api.py', 'cad2gis\managed_agent.py', 'cad2gis\api_models.py', 'services\gallery_api.py', 'cad2gis\deliverable_gallery.py')
        $parts = @($revisionFiles | ForEach-Object {
            $fileDigest = [Security.Cryptography.SHA256]::Create()
            $stream = [IO.File]::OpenRead((Join-Path $projectRoot $_))
            try { [BitConverter]::ToString($fileDigest.ComputeHash($stream)).Replace('-', '').ToLowerInvariant() }
            finally { $stream.Dispose(); $fileDigest.Dispose() }
        })
        $digest = [Security.Cryptography.SHA256]::Create()
        try { $expectedRevision = [BitConverter]::ToString($digest.ComputeHash([Text.Encoding]::ASCII.GetBytes(($parts -join ':')))).Replace('-', '').ToLowerInvariant() }
        finally { $digest.Dispose() }
        if (-not $health.PSObject.Properties['backend_revision'] -or $health.backend_revision -ne $expectedRevision) {
            throw 'The FiberWeave backend on port 8000 is outdated. Finish any active task, close the previous backend process, then run Start-FiberWeave.cmd again. Updating the webpage alone does not update Python. Your saved projects are unchanged.'
        }
    }
    if (-not $health) {
        $logs = Join-Path $projectRoot 'data\temp\web-runtime'
        New-Item -ItemType Directory -Path $logs -Force | Out-Null
        $env:PYTHONIOENCODING = 'utf-8'
        $existingPythonPath = $env:PYTHONPATH
        $env:PYTHONPATH = if ($existingPythonPath) { "$projectRoot;$existingPythonPath" } else { $projectRoot }
        $apiProcess = Start-Process -FilePath $Python -ArgumentList '-m','services.conversion_api' -WorkingDirectory $projectRoot -WindowStyle Hidden -RedirectStandardOutput (Join-Path $logs 'api.log') -RedirectStandardError (Join-Path $logs 'api-error.log') -PassThru
        $ready = $false
        for ($attempt = 0; $attempt -lt 30; $attempt++) {
            Start-Sleep -Seconds 1
            if ($apiProcess.HasExited) { break }
            try {
                $health = Get-FiberWeaveHealth -TimeoutSec 1
                if ($health.service -eq 'cad2gis' -and $health.PSObject.Properties['workspace'] -and $health.workspace -eq $repoRoot) { $ready = $true; break }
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
