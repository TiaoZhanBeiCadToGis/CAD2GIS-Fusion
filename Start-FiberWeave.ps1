[CmdletBinding()]
param(
    [switch]$NoBrowser,
    [switch]$RequireAI,
    [switch]$UseDeepSeekSession,
    [switch]$SkipModelProbe,
    [switch]$ValidateOnly,
    [switch]$InstallDependencies,
    [switch]$Rebuild,
    [string]$Python = '',
    [ValidateSet('qwen3:0.6b','qwen3:1.7b','qwen3:4b','qwen3:8b')]
    [string]$Model = 'qwen3:4b'
)
$ErrorActionPreference = 'Stop'
$env:PYTHONIOENCODING = 'utf-8'
Set-Location -LiteralPath $PSScriptRoot

function Restore-FiberWeaveWebsite {
    param([string]$ArchivePath, [string]$Destination)

    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $destinationRoot = [System.IO.Path]::GetFullPath($Destination).TrimEnd('\', '/')
    $destinationPrefix = $destinationRoot + [System.IO.Path]::DirectorySeparatorChar
    $archivePrefix = 'FiberWeave/web/dist/'
    $archive = $null
    try {
        $archive = [System.IO.Compression.ZipFile]::OpenRead($ArchivePath)
        $files = New-Object System.Collections.Generic.List[object]
        $targets = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
        $index = $null
        foreach ($entry in $archive.Entries) {
            if (-not $entry.FullName.StartsWith($archivePrefix, [System.StringComparison]::Ordinal)) { continue }
            $relative = $entry.FullName.Substring($archivePrefix.Length)
            if (-not $relative) { continue }
            if ([System.IO.Path]::IsPathRooted($relative) -or $relative.Contains(':') -or $relative.Contains('\') -or (($relative -split '/') -contains '..')) {
                throw "Unsafe prebuilt website archive path: $($entry.FullName)"
            }
            $target = [System.IO.Path]::GetFullPath([System.IO.Path]::Combine($destinationRoot, $relative))
            if (-not $target.StartsWith($destinationPrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
                throw "Unsafe prebuilt website archive path: $($entry.FullName)"
            }
            # Do not follow pre-existing junctions/symlinks outside the extracted directory.
            $ancestor = $target
            while ($ancestor -and $ancestor.StartsWith($PSScriptRoot, [System.StringComparison]::OrdinalIgnoreCase)) {
                if ((Test-Path -LiteralPath $ancestor) -and ((Get-Item -LiteralPath $ancestor -Force).Attributes -band [System.IO.FileAttributes]::ReparsePoint)) {
                    throw "Unsafe extraction target is a link: $ancestor"
                }
                $ancestor = Split-Path $ancestor -Parent
            }
            if ($entry.FullName.EndsWith('/')) { continue }
            if (-not $targets.Add($target)) { throw "Unsafe duplicate archive destination: $($entry.FullName)" }
            $file = @{ Entry = $entry; Target = $target }
            if ($relative -eq 'index.html') { $index = $file } else { $files.Add($file) }
        }
        if (-not $index -or $index.Entry.Length -eq 0) { throw 'The bundled release does not contain a valid FiberWeave/web/dist/index.html.' }
        # Validate every path before writing; index.html is the completion marker and goes last.
        $files.Add($index)
        foreach ($file in $files) {
            [void][System.IO.Directory]::CreateDirectory((Split-Path $file.Target -Parent))
            [System.IO.Compression.ZipFileExtensions]::ExtractToFile($file.Entry, $file.Target, $true)
        }
        Write-Host 'Restored the prebuilt website from the bundled release.'
    }
    catch {
        throw "Prebuilt website restoration failed: $($_.Exception.Message) Download a fresh FiberWeave-Web.zip, or use -Rebuild with Node.js and pnpm installed."
    }
    finally {
        if ($archive) { $archive.Dispose() }
    }
}

$bundledRelease = Join-Path $PSScriptRoot 'releases\FiberWeave-Web.zip'
if (-not $Rebuild -and -not (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'web\dist\index.html') -PathType Leaf) -and (Test-Path -LiteralPath $bundledRelease -PathType Leaf)) {
    try {
        Restore-FiberWeaveWebsite -ArchivePath $bundledRelease -Destination (Join-Path $PSScriptRoot 'web\dist')
    }
    catch {
        $logRoot = Join-Path $PSScriptRoot 'project\data\temp\web-runtime'
        New-Item -ItemType Directory -Path $logRoot -Force | Out-Null
        $_.Exception.Message | Set-Content -LiteralPath (Join-Path $logRoot 'launcher-error.log') -Encoding UTF8
        [Console]::Error.WriteLine($_.Exception.Message)
        exit 1
    }
}
$global:LASTEXITCODE = 0
& (Join-Path $PSScriptRoot 'web\open-fiberweave.ps1') @PSBoundParameters -Silent
exit $LASTEXITCODE
