[CmdletBinding()]
param(
    [string]$Python = '',
    [switch]$ValidateOnly,
    [switch]$InstallDependencies,
    [switch]$NoBrowser,
    [switch]$Silent
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$repoRoot = [System.IO.Path]::GetFullPath((Split-Path $PSScriptRoot -Parent))
$startScript = Join-Path $repoRoot 'web\start-web.ps1'
$url = 'http://127.0.0.1:8000/'

function Resolve-FiberWeavePython {
    param([string]$Requested)

    if ($Requested) {
        if (Test-Path -LiteralPath $Requested -PathType Leaf) {
            return [System.IO.Path]::GetFullPath($Requested)
        }
        $requestedCommand = Get-Command $Requested -ErrorAction SilentlyContinue
        if ($requestedCommand) { return $requestedCommand.Source }
        throw "The requested Python executable does not exist: $Requested"
    }

    $candidates = @(
        (Join-Path $repoRoot '.venv\Scripts\python.exe'),
        (Join-Path $repoRoot 'project\.venv\Scripts\python.exe')
    )
    $worktreeParent = Split-Path $repoRoot -Parent
    if ((Split-Path $worktreeParent -Leaf) -eq '.worktrees') {
        $mainRoot = Split-Path $worktreeParent -Parent
        $candidates += Join-Path $mainRoot '.venv\Scripts\python.exe'
        $candidates += Join-Path $mainRoot 'project\.venv\Scripts\python.exe'
    }
    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate -PathType Leaf) {
            return [System.IO.Path]::GetFullPath($candidate)
        }
    }
    $pythonCommand = Get-Command python -ErrorAction SilentlyContinue
    if ($pythonCommand) { return $pythonCommand.Source }
    throw 'Python was not found. Install Python 3.12 and the project dependencies from README.md.'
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
    if (-not (Test-Path -LiteralPath $startScript -PathType Leaf)) {
        throw "The website startup script does not exist: $startScript"
    }
    $resolvedPython = Resolve-FiberWeavePython -Requested $Python
    $configuration = [ordered]@{
        repo_root = $repoRoot
        python = $resolvedPython
        start_script = [System.IO.Path]::GetFullPath($startScript)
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
    $startParameters = @{
        Production = $true
        Python = $resolvedPython
    }
    if (-not $InstallDependencies -and (Test-Path -LiteralPath (Join-Path $repoRoot 'web\node_modules'))) {
        $startParameters.SkipInstall = $true
    }
    "Starting FiberWeave from $repoRoot" | Set-Content -LiteralPath $launcherLog -Encoding UTF8
    & $startScript @startParameters
    "Ready: $url" | Add-Content -LiteralPath $launcherLog -Encoding UTF8
    if (Test-Path -LiteralPath $launcherErrorLog) {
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
