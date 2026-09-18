[CmdletBinding()]
param(
    [switch]$CheckOnly,
    [switch]$InstallPythonDependencies,
    [switch]$InstallWebDependencies,
    [switch]$InstallOllama,
    [switch]$PullModel,
    [switch]$InstallQgis,
    [switch]$InstallOda,
    [switch]$All,
    [ValidateSet('qwen3:0.6b','qwen3:1.7b','qwen3:4b','qwen3:8b')]
    [string]$Model = 'qwen3:4b',
    [string]$Python = '',
    [switch]$NoBrowser
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$env:PYTHONIOENCODING = 'utf-8'
$projectRoot = Split-Path $PSScriptRoot -Parent
$repoRoot = Split-Path $projectRoot -Parent
$modelScript = Join-Path $PSScriptRoot 'start-local-model.ps1'
$odaUrl = 'https://www.opendesign.com/guestfiles/oda_file_converter'

function Resolve-ProjectPython {
    param([string]$Requested)
    if ($Requested) {
        if (Test-Path -LiteralPath $Requested -PathType Leaf) { return [System.IO.Path]::GetFullPath($Requested) }
        $requestedCommand = Get-Command $Requested -ErrorAction SilentlyContinue
        if ($requestedCommand) { return $requestedCommand.Source }
        throw "Python does not exist: $Requested"
    }
    $candidates = @(
        (Join-Path $repoRoot '.venv\Scripts\python.exe'),
        (Join-Path $projectRoot '.venv\Scripts\python.exe')
    )
    $worktreeParent = Split-Path $repoRoot -Parent
    if ((Split-Path $worktreeParent -Leaf) -eq '.worktrees') {
        $mainRoot = Split-Path $worktreeParent -Parent
        $candidates += Join-Path $mainRoot 'project\.venv\Scripts\python.exe'
        $candidates += Join-Path $mainRoot '.venv\Scripts\python.exe'
    }
    $resolved = $candidates | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
    if ($resolved) { return [System.IO.Path]::GetFullPath($resolved) }
    $command = Get-Command python -ErrorAction SilentlyContinue
    if ($command) {
        $found = & $command.Source -c 'import sys; print(sys.executable)' 2>$null
        if ($LASTEXITCODE -eq 0 -and $found) { return [string]($found | Select-Object -Last 1) }
    }
    $launcher = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($launcher) {
        $found = & $launcher.Source -3 -c 'import sys; print(sys.executable)' 2>$null
        if ($LASTEXITCODE -eq 0 -and $found) { return [string]($found | Select-Object -Last 1) }
    }
    throw 'Python was not found. Install Python 3.12 (64-bit) from https://www.python.org/downloads/windows/ with the Python launcher or Add python.exe to PATH enabled, then retry.'
}

function Find-OdaConverter {
    if ($env:ODA_CONVERTER -and (Test-Path -LiteralPath $env:ODA_CONVERTER -PathType Leaf)) {
        return [System.IO.Path]::GetFullPath($env:ODA_CONVERTER)
    }
    if ($env:LOCALAPPDATA) {
        $userOdaRoot = Join-Path $env:LOCALAPPDATA 'Programs\ODA'
        if (Test-Path -LiteralPath $userOdaRoot -PathType Container) {
            $userInstall = Get-ChildItem -LiteralPath $userOdaRoot -Filter 'ODAFileConverter.exe' -File -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($userInstall) { return $userInstall.FullName }
        }
    }
    $roots = @($env:ProgramFiles, ${env:ProgramFiles(x86)}) | Where-Object { $_ }
    foreach ($root in $roots) {
        $found = Get-ChildItem -LiteralPath $root -Filter 'ODAFileConverter.exe' -File -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($found) { return $found.FullName }
    }
    return $null
}

$actions = [ordered]@{
    python = [ordered]@{ state = 'PLANNED'; command = 'python -m venv .venv; .venv/Scripts/python.exe -m pip install -r project/requirements.txt' }
    web = [ordered]@{ state = 'PLANNED'; command = 'pnpm --dir web install --frozen-lockfile' }
    ollama = [ordered]@{ state = 'PLANNED'; command = 'project/scripts/start-local-model.ps1 -Download' }
    model = [ordered]@{ state = 'PLANNED'; command = "ollama pull $Model" }
    qgis = [ordered]@{
        state = 'PLANNED'
        package_id = 'OSGeo.QGIS_LTR'
        command = 'winget install --exact --id OSGeo.QGIS_LTR --accept-source-agreements --accept-package-agreements --silent'
    }
    oda = [ordered]@{
        state = if (Find-OdaConverter) { 'INSTALLED' } else { 'NEEDS_USER_ACTION' }
        official_url = $odaUrl
        command = 'Download and run the official Windows x64 installer, then rerun the probe.'
    }
}

if ($CheckOnly) {
    [ordered]@{ mode = 'CHECK_ONLY'; requested_model = $Model; actions = $actions } | ConvertTo-Json -Depth 6 -Compress
    exit 0
}
if (-not ($All -or $InstallPythonDependencies -or $InstallWebDependencies -or $InstallOllama -or $PullModel -or $InstallQgis -or $InstallOda)) {
    throw 'Choose -CheckOnly, -All, or at least one install switch.'
}
if ($All) {
    $InstallPythonDependencies = $true
    $InstallWebDependencies = $true
    $InstallOllama = $true
    $PullModel = $true
    $InstallQgis = $true
    $InstallOda = $true
}

$logRoot = Join-Path $projectRoot 'data\temp\web-runtime\setup'
New-Item -ItemType Directory -Path $logRoot -Force | Out-Null
$results = [ordered]@{}

if ($InstallPythonDependencies) {
    $resolvedPython = Resolve-ProjectPython -Requested $Python
    $venvRoot = Join-Path $repoRoot '.venv'
    $venvPython = Join-Path $venvRoot 'Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $venvPython -PathType Leaf)) {
        & $resolvedPython -m venv $venvRoot *> (Join-Path $logRoot 'python.log')
        if ($LASTEXITCODE -ne 0) { throw "Could not create .venv. Install Python 3.12 (64-bit) with venv support. Read $logRoot\python.log" }
    }
    & $venvPython -m pip install --disable-pip-version-check -r (Join-Path $projectRoot 'requirements.txt') *>> (Join-Path $logRoot 'python.log')
    if ($LASTEXITCODE -ne 0) { throw 'Python dependency installation failed. See setup/python.log.' }
    $results.python = @{ state = 'READY'; executable = $venvPython }
}
if ($InstallWebDependencies) {
    $pnpm = Get-Command pnpm.cmd -ErrorAction SilentlyContinue
    if (-not $pnpm) { $pnpm = Get-Command pnpm -ErrorAction Stop }
    & $pnpm.Source --dir (Join-Path $repoRoot 'web') install --frozen-lockfile *> (Join-Path $logRoot 'web.log')
    if ($LASTEXITCODE -ne 0) { throw 'Web dependency installation failed. See setup/web.log.' }
    $results.web = @{ state = 'READY' }
}
if ($InstallOllama -or $PullModel) {
    $modelArgs = @{ Model = $Model; Download = $true }
    $modelOutput = & $modelScript @modelArgs
    if (-not $?) { throw 'Ollama/model setup failed.' }
    $results.model = $modelOutput | ConvertFrom-Json
}
if ($InstallQgis) {
    $qgis = Get-Command winget -ErrorAction Stop
    & $qgis.Source install --exact --id OSGeo.QGIS_LTR --accept-source-agreements --accept-package-agreements --silent *> (Join-Path $logRoot 'qgis.log')
    if ($LASTEXITCODE -ne 0) { throw 'QGIS LTR installation failed. See setup/qgis.log.' }
    $results.qgis = @{ state = 'INSTALLED'; reason = 'HOST_SMOKE_REQUIRED' }
}
if ($InstallOda) {
    $oda = Find-OdaConverter
    if ($oda) {
        $results.oda = @{ state = 'INSTALLED'; reason = 'DWG_SMOKE_REQUIRED' }
    } else {
        $results.oda = @{ state = 'NEEDS_USER_ACTION'; official_url = $odaUrl }
        if (-not $NoBrowser) { Start-Process $odaUrl }
    }
}

[ordered]@{ mode = 'SETUP'; requested_model = $Model; results = $results } | ConvertTo-Json -Depth 8 -Compress
