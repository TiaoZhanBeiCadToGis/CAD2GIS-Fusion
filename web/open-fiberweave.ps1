[CmdletBinding()]
param(
    [string]$Python = '',
    [ValidateSet('qwen3:0.6b','qwen3:1.7b','qwen3:4b','qwen3:8b')]
    [string]$Model = 'qwen3:4b',
    [switch]$ValidateOnly,
    [switch]$InstallDependencies,
    [switch]$Rebuild,
    [switch]$RequireAI,
    [switch]$SkipModelProbe,
    [switch]$NoBrowser,
    [switch]$Silent
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$env:PYTHONIOENCODING = 'utf-8'

$repoRoot = [System.IO.Path]::GetFullPath((Split-Path $PSScriptRoot -Parent))
$startScript = Join-Path $repoRoot 'web\start-web.ps1'
$modelStartScript = Join-Path $repoRoot 'project\scripts\start-local-model.ps1'
$url = 'http://127.0.0.1:8000/'
$healthUrls = @(
    'http://127.0.0.1:11434/api/tags',
    'http://127.0.0.1:8000/health',
    'http://127.0.0.1:8000/models'
)

function Test-FiberWeavePython {
    param([string]$Executable)
    try {
        & $Executable -c 'import sys; sys.exit(0 if (3,12) <= sys.version_info[:2] < (3,14) and sys.maxsize > 2**32 else 1)' 2>$null
        return $LASTEXITCODE -eq 0
    } catch { return $false }
}

function Resolve-FiberWeavePython {
    param([string]$Requested)

    if ($Requested) {
        if (Test-Path -LiteralPath $Requested -PathType Leaf) {
            if (-not (Test-FiberWeavePython $Requested)) { throw 'Use a working 64-bit Python 3.12 or 3.13 interpreter.' }
            return [System.IO.Path]::GetFullPath($Requested)
        }
        $requestedCommand = Get-Command $Requested -ErrorAction SilentlyContinue
        if ($requestedCommand -and (Test-FiberWeavePython $requestedCommand.Source)) { return $requestedCommand.Source }
        throw "The requested Python executable does not exist: $Requested"
    }

    $candidates = @(
        (Join-Path $repoRoot '.venv\Scripts\python.exe'),
        (Join-Path $repoRoot 'project\.venv\Scripts\python.exe'),
        (Join-Path $env:LOCALAPPDATA 'FiberWeave\Python313\python.exe')
    )
    $worktreeParent = Split-Path $repoRoot -Parent
    if ((Split-Path $worktreeParent -Leaf) -eq '.worktrees') {
        $mainRoot = Split-Path $worktreeParent -Parent
        $candidates += Join-Path $mainRoot '.venv\Scripts\python.exe'
        $candidates += Join-Path $mainRoot 'project\.venv\Scripts\python.exe'
    }
    foreach ($candidate in $candidates) {
        if ((Test-Path -LiteralPath $candidate -PathType Leaf) -and (Test-FiberWeavePython $candidate)) {
            return [System.IO.Path]::GetFullPath($candidate)
        }
    }
    $pythonCommand = Get-Command python -ErrorAction SilentlyContinue
    if ($pythonCommand -and (Test-FiberWeavePython $pythonCommand.Source)) {
        $found = & $pythonCommand.Source -c 'import sys; print(sys.executable)' 2>$null
        if ($LASTEXITCODE -eq 0 -and $found) { return [string]($found | Select-Object -Last 1) }
    }
    $pythonLauncher = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($pythonLauncher) {
        $found = & $pythonLauncher.Source -3 -c 'import sys; print(sys.executable)' 2>$null
        if ($LASTEXITCODE -eq 0 -and $found -and (Test-FiberWeavePython ([string]($found | Select-Object -Last 1)))) { return [string]($found | Select-Object -Last 1) }
    }
    return & (Join-Path $repoRoot 'project\scripts\ensure-python.ps1') -CheckOnly:$ValidateOnly
}

function Show-FiberWeaveError {
    param([string]$Message)

    try {
        Add-Type -AssemblyName System.Windows.Forms
        [System.Windows.Forms.MessageBox]::Show(
            $Message,
            'FiberWeave startup failed',
            [System.Windows.Forms.MessageBoxButtons]::OK,
            [System.Windows.Forms.MessageBoxIcon]::Error
        ) | Out-Null
    }
    catch {
        Write-Error $Message
    }
}

try {
    if ($RequireAI -and $SkipModelProbe) {
        throw '-RequireAI and -SkipModelProbe cannot be used together.'
    }
    if (-not (Test-Path -LiteralPath $startScript -PathType Leaf)) {
        throw "The website startup script does not exist: $startScript"
    }
    if (-not (Test-Path -LiteralPath $modelStartScript -PathType Leaf)) {
        throw "The model startup script does not exist: $modelStartScript"
    }
    $resolvedPython = Resolve-FiberWeavePython -Requested $Python
    $configuration = [ordered]@{
        repo_root = $repoRoot
        python = $resolvedPython
        start_script = [System.IO.Path]::GetFullPath($startScript)
        model = $Model
        model_start_script = [System.IO.Path]::GetFullPath($modelStartScript)
        health_urls = $healthUrls
        url = $url
    }
    if ($ValidateOnly) {
        $configuration | ConvertTo-Json -Compress
        exit 0
    }

    $logRoot = Join-Path $repoRoot 'project\data\temp\web-runtime'
    New-Item -ItemType Directory -Path $logRoot -Force | Out-Null
    $launcherLog = Join-Path $logRoot 'launcher.log'
    $launcherErrorLog = Join-Path $logRoot 'launcher-error.log'
    "Starting FiberWeave from $repoRoot" | Set-Content -LiteralPath $launcherLog -Encoding UTF8
    $dependencyProbe = @'
import sys
try:
    import fastapi, uvicorn, ezdxf, geopandas, scipy, multipart, pypdf, yaml, openai, dotenv, openpyxl
except Exception as error:
    print(error)
    sys.exit(1)
'@
    & $resolvedPython -c $dependencyProbe *> (Join-Path $logRoot 'python-check.log')
    if ($LASTEXITCODE -ne 0 -or $InstallDependencies) {
        Write-Host 'First-run setup: creating .venv and installing Python dependencies. Internet access is required; no AI model will be downloaded.'
        $setupScript = Join-Path $repoRoot 'project\scripts\setup-local-runtime.ps1'
        $setupResult = & $setupScript -InstallPythonDependencies -Python $resolvedPython | ConvertFrom-Json
        $resolvedPython = $setupResult.results.python.executable
    }
    $aiReady = $false
    $aiFailure = $null

    if (-not $SkipModelProbe) {
        try {
            $modelResult = & $modelStartScript -Model $Model | ConvertFrom-Json
            $aiReady = $modelResult.actual_inference -eq $true
            if (-not $aiReady) { throw 'The local model did not pass actual inference.' }
        }
        catch {
            $aiFailure = $_.Exception.Message
            if ($RequireAI) {
                throw "Local AI is required but unavailable: $aiFailure"
            }
        }
    }

    $startParameters = @{
        Production = $true
        Python = $resolvedPython
        Model = $Model
        Rebuild = $Rebuild
    }
    if (-not $InstallDependencies -and (Test-Path -LiteralPath (Join-Path $repoRoot 'web\node_modules'))) {
        $startParameters.SkipInstall = $true
    }
    @(
        "Starting FiberWeave from $repoRoot"
        "model=$Model"
        "ai_ready=$($aiReady.ToString().ToLowerInvariant())"
    ) | Set-Content -LiteralPath $launcherLog -Encoding UTF8
    & $startScript @startParameters
    if (-not $?) { throw 'Website startup failed. Read api-error.log in the runtime log directory.' }
    "Ready: $url" | Add-Content -LiteralPath $launcherLog -Encoding UTF8

    if ($aiFailure) {
        @(
            'ai_ready=false'
            "model=$Model"
            "reason=$aiFailure"
            "remediation=powershell -NoProfile -ExecutionPolicy Bypass -File `"$repoRoot\project\scripts\setup-local-runtime.ps1`" -InstallOllama -PullModel -Model $Model"
        ) | Set-Content -LiteralPath $launcherErrorLog -Encoding UTF8
    }
    elseif (Test-Path -LiteralPath $launcherErrorLog) {
        Remove-Item -LiteralPath $launcherErrorLog -Force
    }
    if (-not $NoBrowser) {
        Start-Process $url
    }
}
catch {
    $message = $_.Exception.Message
    $fallbackLogRoot = Join-Path $repoRoot 'project\data\temp\web-runtime'
    New-Item -ItemType Directory -Path $fallbackLogRoot -Force | Out-Null
    $message | Set-Content -LiteralPath (Join-Path $fallbackLogRoot 'launcher-error.log') -Encoding UTF8
    if ($Silent) {
        [Console]::Error.WriteLine($message)
    }
    else {
        Show-FiberWeaveError -Message "$message`n`nLog directory: $fallbackLogRoot"
    }
    exit 1
}
