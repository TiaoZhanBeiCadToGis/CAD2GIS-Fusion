param(
    [string]$QgisRoot = '',
    [switch]$Verify
)
$ErrorActionPreference = 'Stop'
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
if (-not $QgisRoot) {
    $candidates = @('D:/', $env:ProgramFiles) | ForEach-Object {
        if (Test-Path -LiteralPath $_) {
            Get-ChildItem -LiteralPath $_ -Directory -Filter 'QGIS*' -ErrorAction SilentlyContinue
        }
    }
    $QgisRoot = $candidates | Where-Object {
        Test-Path -LiteralPath (Join-Path $_.FullName 'bin/qgis-ltr.bat')
    } | Sort-Object Name -Descending | Select-Object -First 1 -ExpandProperty FullName
}
if (-not $QgisRoot) { throw 'Specify -QgisRoot pointing to your QGIS 3.44 installation.' }
$launcher = Join-Path $QgisRoot 'bin/qgis-ltr.bat'
if (-not (Test-Path -LiteralPath $launcher)) { throw "QGIS launcher missing: $launcher" }
$runId = (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + ([guid]::NewGuid().ToString('N').Substring(0, 6))
$output = Join-Path $repoRoot "project/data/temp/q1-$runId"
$profiles = Join-Path $output 'profiles'
$null = New-Item -ItemType Directory -Path $profiles -Force
$scriptFile = Join-Path $PSScriptRoot 'q1_qgis_demo.py'
$variables = @('FIBERWEAVE_Q1_ROOT', 'FIBERWEAVE_Q1_OUTPUT', 'FIBERWEAVE_Q1_AUTOTEST')
$previous = @{}
foreach ($name in $variables) { $previous[$name] = [Environment]::GetEnvironmentVariable($name, 'Process') }
try {
    $env:FIBERWEAVE_Q1_ROOT = $repoRoot
    $env:FIBERWEAVE_Q1_OUTPUT = $output
    $env:FIBERWEAVE_Q1_AUTOTEST = $(if ($Verify) { '1' } else { '0' })
    $arguments = @('--nologo', '--noversioncheck', '--noplugins', '--profiles-path',
        ('"' + $profiles + '"'), '--profile', 'fiberweave-q1', '--code', ('"' + $scriptFile + '"'))
    # Hide the batch launcher console; QGIS itself remains visible as requested.
    Start-Process -FilePath $launcher -ArgumentList $arguments -WorkingDirectory $repoRoot -WindowStyle Hidden
} finally {
    foreach ($name in $variables) { [Environment]::SetEnvironmentVariable($name, $previous[$name], 'Process') }
}
Write-Output "QGIS Q1 output: $output"
Write-Output "Report: $(Join-Path $output 'report.json')"
