[CmdletBinding()]
param([switch]$CheckOnly)
$ErrorActionPreference = 'Stop'
function Get-RuntimeHash([string]$Path) {
    $stream = [IO.File]::OpenRead($Path)
    $sha = [Security.Cryptography.SHA256]::Create()
    try { return [BitConverter]::ToString($sha.ComputeHash($stream)).Replace('-', '') }
    finally { $sha.Dispose(); $stream.Dispose() }
}
$version = '3.13.15'
$expectedHash = '6479223746CDFB79D25865110D6F524AC98DE081324E119AF1DC3AE36BDDC7A5'
$installRoot = Join-Path $env:LOCALAPPDATA 'FiberWeave\Python313'
$managedRoot = [IO.Path]::GetFullPath((Join-Path $env:LOCALAPPDATA 'FiberWeave')) + [IO.Path]::DirectorySeparatorChar
$python = Join-Path $installRoot 'python.exe'
if (Test-Path -LiteralPath $python -PathType Leaf) {
    & $python -c 'import sys,venv; assert sys.version_info[:2] == (3,13) and sys.maxsize > 2**32' 2>$null
    if ($LASTEXITCODE -eq 0) { return $python }
    throw "The managed Python runtime is damaged: $installRoot. Repair Python or use -Python with a working interpreter."
}
if ($CheckOnly) { throw 'Python is not installed. Start without -ValidateOnly to download the verified Python runtime.' }
if (-not [Environment]::Is64BitOperatingSystem -or $env:PROCESSOR_ARCHITECTURE -eq 'ARM64') {
    throw 'Automatic Python setup supports Windows x64. Install a compatible Python 3.12/3.13 manually on this device.'
}
$cache = Join-Path $env:LOCALAPPDATA 'FiberWeave\Downloads'
New-Item -ItemType Directory -Path $cache -Force | Out-Null
$installer = Join-Path $cache "python-$version-amd64.zip"
# Full application-local runtime from the official Windows release manifest.
# This ZIP includes venv/pip; it is not the restricted embeddable distribution.
$url = "https://www.python.org/ftp/python/$version/python-$version-amd64.zip"
Write-Host "Preparing Python $version for FiberWeave. The first launch requires Internet access."
if (-not (Test-Path -LiteralPath $installer) -or (Get-RuntimeHash $installer) -ne $expectedHash) {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $ProgressPreference = 'SilentlyContinue'
    Invoke-WebRequest -Uri $url -OutFile ($installer + '.download') -UseBasicParsing -TimeoutSec 300
    if ((Get-RuntimeHash ($installer + '.download')) -ne $expectedHash) {
        throw 'Python download checksum verification failed. No runtime was loaded; retry on a reliable connection.'
    }
    Move-Item -LiteralPath ($installer + '.download') -Destination $installer -Force
}
Add-Type -AssemblyName System.IO.Compression.FileSystem
$staging = $installRoot + '.staging-' + [Guid]::NewGuid().ToString('N')
$prefix = [IO.Path]::GetFullPath($staging) + [IO.Path]::DirectorySeparatorChar
$archive = [IO.Compression.ZipFile]::OpenRead($installer)
try {
    foreach ($entry in $archive.Entries) {
        $target = [IO.Path]::GetFullPath((Join-Path $staging $entry.FullName))
        if (-not $target.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase) -or $entry.FullName.Contains(':')) {
            throw 'Unsafe Python archive path; runtime was not loaded.'
        }
    }
} finally { $archive.Dispose() }
[IO.Compression.ZipFile]::ExtractToDirectory($installer, $staging)
$stagingPython = Join-Path $staging 'python.exe'
& $stagingPython -c 'import sys,venv,ensurepip; assert sys.version_info[:2] == (3,13) and sys.maxsize > 2**32'
if ($LASTEXITCODE -ne 0) { throw 'The downloaded Python failed its runtime check.' }
if (-not [IO.Path]::GetFullPath($staging).StartsWith($managedRoot, [StringComparison]::OrdinalIgnoreCase) -or
    -not [IO.Path]::GetFullPath($installRoot).StartsWith($managedRoot, [StringComparison]::OrdinalIgnoreCase)) { throw 'Invalid runtime destination.' }
[IO.Directory]::Move($staging, $installRoot)
& $python -c 'import sys,venv; assert sys.version_info[:2] == (3,13) and sys.maxsize > 2**32'
if ($LASTEXITCODE -ne 0) { throw 'The installed Python failed its runtime check.' }
return $python
