[CmdletBinding()]
param(
    [string]$PackagePath = '',
    [string]$ProfileDirectory = ''
)

$ErrorActionPreference = 'Stop'
if (-not $PackagePath) { $PackagePath = Join-Path $PSScriptRoot '..\..\releases\FiberWeave-QGIS.zip' }
if (-not $ProfileDirectory) { $ProfileDirectory = Join-Path $env:APPDATA 'QGIS\QGIS3\profiles\default' }
if (Get-Process -Name 'qgis-ltr-bin','qgis-bin' -ErrorAction SilentlyContinue) {
    throw 'Save your projects and close every QGIS window before installing.'
}
$package = (Resolve-Path -LiteralPath $PackagePath).Path
$profile = (Resolve-Path -LiteralPath $ProfileDirectory).Path
$pythonRoot = [IO.Path]::GetFullPath((Join-Path $profile 'python'))
$pluginsRoot = Join-Path $pythonRoot 'plugins'
$target = [IO.Path]::GetFullPath((Join-Path $pluginsRoot 'fiberweave'))
$stageRoot = Join-Path $pythonRoot ('.fiberweave-install-' + [guid]::NewGuid().ToString('N'))
$staged = Join-Path $stageRoot 'fiberweave'
$backupRoot = Join-Path $pythonRoot ('plugin-backups\FiberWeave-' + (Get-Date -Format 'yyyyMMdd-HHmmss-fff'))
if (-not $target.StartsWith($pluginsRoot + '\', [StringComparison]::OrdinalIgnoreCase)) { throw 'Invalid plugin target' }

# Validate the complete ZIP before exposing it to QGIS plugin discovery.
Add-Type -AssemblyName System.IO.Compression.FileSystem
$archive = [IO.Compression.ZipFile]::OpenRead($package)
try {
    foreach ($entry in $archive.Entries) {
        if (-not $entry.FullName.StartsWith('fiberweave/') -or $entry.FullName.Contains('..') -or $entry.FullName.Contains('\')) {
            throw "Unexpected ZIP path: $($entry.FullName)"
        }
    }
    foreach ($name in @('fiberweave/__init__.py','fiberweave/metadata.txt','fiberweave/plugin.py','fiberweave/engine/cad2gis/pipeline.py')) {
        if (-not $archive.GetEntry($name)) { throw "Incomplete plugin ZIP: $name" }
    }
} finally { $archive.Dispose() }
New-Item -ItemType Directory -Path $stageRoot -Force | Out-Null
# Windows PowerShell's Expand-Archive is slow on a ~1,850-entry plugin bundle
# and can abort while cleaning extracted items. The .NET extractor validates
# entry names above and copies the same archive atomically into the stage.
[IO.Compression.ZipFile]::ExtractToDirectory($package, $stageRoot)
$entrySource = Get-Content -LiteralPath (Join-Path $staged '__init__.py') -Raw -Encoding UTF8
if ($entrySource -notmatch '(?m)^def classFactory\(iface\):') { throw 'Plugin classFactory entry is invalid; existing installation unchanged.' }
New-Item -ItemType Directory -Path $pluginsRoot -Force | Out-Null

# Detect prior product installations by metadata, without shipping a legacy module.
$previous = @(Get-ChildItem -LiteralPath $pluginsRoot -Directory | Where-Object {
    $metadata = Join-Path $_.FullName 'metadata.txt'
    (Test-Path -LiteralPath $metadata) -and
        ((Get-Content -LiteralPath $metadata -Raw -Encoding UTF8) -match '(?m)^name=FiberWeave\r?$')
})
if ((Test-Path -LiteralPath $target) -and $target -notin @($previous.FullName)) {
    throw 'Target folder is not a recognized FiberWeave installation.'
}
New-Item -ItemType Directory -Path $backupRoot -Force | Out-Null
$moved = @()
$oldSettingsPrefixes = @()
$retiredModules = @()
try {
    foreach ($old in $previous) {
        $oldPath = [IO.Path]::GetFullPath($old.FullName)
        if (-not $oldPath.StartsWith($pluginsRoot + '\', [StringComparison]::OrdinalIgnoreCase)) { throw 'Invalid previous plugin path' }
        $dialog = Join-Path $oldPath 'dialog.py'
        $priorReceipt = Join-Path $oldPath 'installation.json'
        if (Test-Path -LiteralPath $priorReceipt) {
            $prior = Get-Content -LiteralPath $priorReceipt -Raw -Encoding UTF8 | ConvertFrom-Json
            $retiredModules += @($prior.previous_modules)
            $oldSettingsPrefixes += @($prior.previous_settings_prefixes)
        }
        if (Test-Path -LiteralPath $dialog) {
            $match = [regex]::Match((Get-Content -LiteralPath $dialog -Raw -Encoding UTF8), 'SETTINGS_PREFIX\s*=\s*"([^"]+)"')
            if ($match.Success) { $oldSettingsPrefixes += $match.Groups[1].Value }
        }
        [IO.Directory]::Move($oldPath, (Join-Path $backupRoot $old.Name))
        $moved += $old.Name
    }
    [IO.Directory]::Move($staged, $target)
} catch {
    if ((Test-Path -LiteralPath $target) -and -not (Test-Path -LiteralPath $staged)) {
        [IO.Directory]::Move($target, (Join-Path $backupRoot 'incomplete-new-install'))
    }
    foreach ($name in $moved) {
        [IO.Directory]::Move((Join-Path $backupRoot $name), (Join-Path $pluginsRoot $name))
    }
    throw
}
$receipt = [ordered]@{
    plugin_id = 'fiberweave'
    target = $target
    package_sha256 = (Get-FileHash -LiteralPath $package -Algorithm SHA256).Hash.ToLowerInvariant()
    backup = $backupRoot
    previous_modules = @($moved + $retiredModules | Select-Object -Unique)
    previous_settings_prefixes = @($oldSettingsPrefixes | Select-Object -Unique)
}
$receipt | ConvertTo-Json -Depth 3 | Set-Content -LiteralPath (Join-Path $target 'installation.json') -Encoding UTF8
$receipt | ConvertTo-Json -Depth 3
