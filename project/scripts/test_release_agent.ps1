[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][ValidateSet('Indonesia','Morocco')][string]$Country,
    [Parameter(Mandatory=$true)][string]$OutputDirectory,
    [string]$DeliveryRoot = '',
    [Parameter(Mandatory=$true)][string]$QgisExecutable
)

$ErrorActionPreference = 'Stop'
$repoRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..'))
$outRoot = [IO.Path]::GetFullPath($OutputDirectory)
if (Test-Path -LiteralPath $outRoot) { throw 'Use a new output directory for each acceptance run.' }
if (-not $DeliveryRoot) { $DeliveryRoot = Join-Path $repoRoot 'project\data\output\final' }
$env:FW_AGENT_ROOT = $repoRoot
$env:FW_AGENT_OUTPUT = $outRoot
$env:FW_AGENT_COUNTRY = $Country
$env:FW_AGENT_DELIVERIES = [IO.Path]::GetFullPath($DeliveryRoot)
$profileRoot = Join-Path $outRoot 'profiles'
$pluginsRoot = Join-Path $profileRoot 'profiles\online-test\python\plugins'
New-Item -ItemType Directory -Force -Path $pluginsRoot | Out-Null
Expand-Archive -LiteralPath (Join-Path $repoRoot 'releases\FiberWeave-QGIS.zip') -DestinationPath $pluginsRoot
$qgisEnv = [IO.Path]::ChangeExtension($QgisExecutable, '.env')
if (Test-Path -LiteralPath $qgisEnv) {
    Get-Content -LiteralPath $qgisEnv | ForEach-Object {
        $pair = $_ -split '=', 2
        if ($pair.Count -eq 2) { [Environment]::SetEnvironmentVariable($pair[0], $pair[1], 'Process') }
    }
}
[Environment]::SetEnvironmentVariable('CAD2GIS_ENGINE_ROOT', $null, 'Process')
[Environment]::SetEnvironmentVariable('CAD2GIS_PROJECT_ROOT', $null, 'Process')
$driver = Join-Path $PSScriptRoot 'acceptance_release_agent.py'
$arguments = @('--nologo', '--noversioncheck', '--profiles-path', ('"' + $profileRoot + '"'),
    '--profile', 'online-test', '--code', ('"' + $driver + '"'))
$testHost = Start-Process -FilePath $QgisExecutable -ArgumentList $arguments -PassThru -WindowStyle Hidden
$testHost.Id | Set-Content -LiteralPath (Join-Path $outRoot 'test-pid.txt')
Write-Output "QGIS PID $($testHost.Id); result: $outRoot\online-report.json"
