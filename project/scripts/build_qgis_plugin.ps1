[CmdletBinding()]
param(
    [string]$OutputDirectory = '',
    [string]$ProductZipName = '',
    [string]$PythonExecutable = 'python',
    [switch]$SourceOnly
)

$ErrorActionPreference = 'Stop'
if (-not $OutputDirectory) { $OutputDirectory = Join-Path $PSScriptRoot '..\dist\qgis-plugin' }
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
if (-not $SourceOnly -and (Test-Path -LiteralPath (Join-Path $projectRoot 'runtime\cold_runtime'))) {
    $releaseName = if ($ProductZipName) { $ProductZipName } else { 'FiberWeave-QGIS.zip' }
    if ([IO.Path]::GetFileName($releaseName) -ne $releaseName -or [IO.Path]::GetExtension($releaseName) -ne '.zip') {
        throw 'ProductZipName must be a plain .zip filename.'
    }
    & $PythonExecutable (Join-Path $PSScriptRoot 'build_qgis_release.py') --output (Join-Path $OutputDirectory $releaseName)
    if ($LASTEXITCODE -ne 0) { throw 'Complete plugin release failed' }
    return
}
$pluginSource = Join-Path $projectRoot 'qgis_plugin\fiberweave'
$outputRoot = [System.IO.Path]::GetFullPath($OutputDirectory)
New-Item -ItemType Directory -Force -Path $outputRoot | Out-Null
$stageRoot = Join-Path $outputRoot ('.stage-' + [guid]::NewGuid().ToString('N'))
$stagePlugin = Join-Path $stageRoot 'fiberweave'
New-Item -ItemType Directory -Force -Path $stagePlugin | Out-Null

try {
    Copy-Item -Path (Join-Path $pluginSource '*') -Destination $stagePlugin -Recurse -Force
    Copy-Item -LiteralPath (Join-Path $projectRoot 'lib\cad_to_gis_convert\LICENSE') `
        -Destination (Join-Path $stagePlugin 'LICENSE') -Force

    if (-not $SourceOnly) {
        $engineRoot = Join-Path $stagePlugin 'engine'
        New-Item -ItemType Directory -Force -Path $engineRoot | Out-Null
        foreach ($folder in @('cad2gis', 'config', 'services')) {
            Copy-Item -LiteralPath (Join-Path $projectRoot $folder) `
                -Destination $engineRoot -Recurse -Force
        }
        $referenceRoot = Join-Path $engineRoot 'data'
        New-Item -ItemType Directory -Force -Path $referenceRoot | Out-Null
        Copy-Item -LiteralPath (Join-Path $projectRoot 'data\reference') -Destination $referenceRoot -Recurse -Force
        # Ship the candidate review UI against the same bundled domain core.
        $reviewUiRoot = Join-Path $engineRoot 'qgis_plugin'
        New-Item -ItemType Directory -Force -Path $reviewUiRoot | Out-Null
        Copy-Item -LiteralPath (Join-Path $projectRoot 'qgis_plugin\cad2gis_design') `
            -Destination $reviewUiRoot -Recurse -Force
        # cad2gis_design is bundled as an internal Python package, not as a
        # second installable QGIS plugin.  QGIS scans every metadata.txt in the
        # ZIP and may select this nested path as the plugin package name.
        $nestedPluginMetadata = Join-Path $reviewUiRoot 'cad2gis_design\metadata.txt'
        if (Test-Path -LiteralPath $nestedPluginMetadata) {
            Remove-Item -LiteralPath $nestedPluginMetadata -Force
        }
        $engineScripts = Join-Path $engineRoot 'scripts'
        New-Item -ItemType Directory -Force -Path $engineScripts | Out-Null
        foreach ($name in @('build_qgis_project.py', 'qgis_interactive_label_hook.py', 'freeze_design_input.py', 'package_corpus_qgis.py', 'build_source_cad_project.py')) {
            Copy-Item -LiteralPath (Join-Path $projectRoot "scripts\$name") `
                -Destination $engineScripts -Force
        }

        # QGIS 3.44 ships the geospatial stack but not ezdxf.  Vendor only the
        # portable Python sources so a package built by Python 3.13 remains
        # loadable by QGIS' Python 3.12; optional binary accelerators fall back
        # to the upstream pure-Python implementation.
        # Windows PowerShell 5.1 may decode child-process stdout with a legacy
        # code page.  Transfer the potentially non-ASCII installation path as
        # ASCII base64, then decode it explicitly as UTF-8.
        $ezdxfSourceOutput = & $PythonExecutable -c "import base64,ezdxf,pathlib; p=str(pathlib.Path(ezdxf.__file__).resolve().parent); print(base64.b64encode(p.encode('utf-8')).decode('ascii'))"
        if ($LASTEXITCODE -ne 0 -or -not $ezdxfSourceOutput) {
            throw "Cannot resolve ezdxf with build Python: $PythonExecutable"
        }
        $ezdxfSourceBase64 = ([string]$ezdxfSourceOutput).Trim()
        $ezdxfSource = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($ezdxfSourceBase64))
        if (-not (Test-Path -LiteralPath $ezdxfSource -PathType Container)) {
            throw "Cannot locate ezdxf. Install it in the build Python environment first."
        }
        $vendorRoot = Join-Path $engineRoot 'vendor'
        New-Item -ItemType Directory -Force -Path $vendorRoot | Out-Null
        Copy-Item -LiteralPath $ezdxfSource -Destination $vendorRoot -Recurse -Force
        Get-ChildItem -LiteralPath (Join-Path $vendorRoot 'ezdxf') -Recurse -File -Filter '*.pyd' |
            Remove-Item -Force

        $sitePackages = Split-Path -Parent $ezdxfSource
        # Source OLE tables/images require olefile; QGIS provides Pillow and
        # openpyxl, but does not ship this pure-Python compound-file decoder.
        $olefileSource = Join-Path $sitePackages 'olefile'
        if (-not (Test-Path -LiteralPath (Join-Path $olefileSource '__init__.py'))) {
            throw 'Cannot locate olefile. Install project/requirements.txt in the build Python first.'
        }
        Copy-Item -LiteralPath $olefileSource -Destination $vendorRoot -Recurse -Force
        & $PythonExecutable (Join-Path $projectRoot 'scripts\vendor_review_runtime.py') $vendorRoot
        if ($LASTEXITCODE -ne 0) { throw 'Cannot package the local review HTTP runtime.' }
        $license = Get-ChildItem -LiteralPath $sitePackages -Directory -Filter 'ezdxf-*.dist-info' |
            ForEach-Object { Join-Path $_.FullName 'licenses\LICENSE' } |
            Where-Object { Test-Path -LiteralPath $_ } |
            Select-Object -First 1
        if ($license) {
            Copy-Item -LiteralPath $license -Destination (Join-Path $vendorRoot 'EZDXF-LICENSE.txt') -Force
        }
    }

    Get-ChildItem -LiteralPath $stageRoot -Recurse -Directory -Filter '__pycache__' |
        ForEach-Object {
            if (-not $_.FullName.StartsWith($stageRoot + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) {
                throw 'Cache cleanup escaped the package staging directory'
            }
            Remove-Item -LiteralPath $_.FullName -Recurse -Force
        }
    # Windows PowerShell 5.1 ignores -Include with -LiteralPath: filtering here
    # would otherwise remove every source file and produce a directory-only ZIP.
    Get-ChildItem -LiteralPath $stageRoot -Recurse -File |
        Where-Object { $_.Extension -in @('.pyc', '.pyo') } |
        Remove-Item -Force

    $zipName = if ($SourceOnly) {
        'fiberweave-source.zip'
    } else {
        'fiberweave-bundled.zip'
    }
    $zipPath = Join-Path $outputRoot $zipName
    if (Test-Path -LiteralPath $zipPath) {
        Remove-Item -LiteralPath $zipPath -Force
    }
    # Python's ZIP writer keeps POSIX entry names on PowerShell 5.1 as well,
    # making the same archive installable by QGIS on Windows and Linux.
    & $PythonExecutable -c "import pathlib,sys,zipfile; root=pathlib.Path(sys.argv[1]); z=zipfile.ZipFile(sys.argv[2],'w',zipfile.ZIP_DEFLATED); [z.write(p,p.relative_to(root).as_posix()) for p in sorted(root.rglob('*')) if p.is_file()]; z.close()" $stageRoot $zipPath
    if ($LASTEXITCODE -ne 0) { throw 'Plugin ZIP creation failed' }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $archive = [IO.Compression.ZipFile]::OpenRead($zipPath)
    try {
        $required = @(
            'fiberweave/__init__.py',
            'fiberweave/metadata.txt',
            'fiberweave/dialog.py'
        )
        if (-not $SourceOnly) {
            $required += @(
                'fiberweave/engine/cad2gis/pipeline.py',
                'fiberweave/engine/vendor/olefile/__init__.py',
                'fiberweave/engine/vendor/olefile/LICENSE.txt',
                'fiberweave/engine/cad2gis/static/delivery_review/workspace.mjs',
                'fiberweave/engine/cad2gis/fibre_topology/__init__.py',
                'fiberweave/engine/qgis_plugin/cad2gis_design/fibre_dock.py',
                'fiberweave/engine/qgis_plugin/cad2gis_design/fibre_adapter.py',
                'fiberweave/engine/qgis_plugin/cad2gis_design/engineering_dock.py',
                'fiberweave/engine/qgis_plugin/cad2gis_design/engineering_adapter.py',
                'fiberweave/engine/qgis_plugin/cad2gis_design/workbench/live.py',
                'fiberweave/engine/qgis_plugin/cad2gis_design/workbench/publication.py',
                'fiberweave/engine/qgis_plugin/cad2gis_design/workbench/drawing.py',
                'fiberweave/engine/cad2gis/design/live_assurance.py',
                'fiberweave/engine/qgis_plugin/cad2gis_design/workbench/delivery.py',
                'fiberweave/engine/qgis_plugin/cad2gis_design/map_tools/inspect.py',
                'fiberweave/engine/cad2gis/design/engineering_workspace.py',
                'fiberweave/engine/cad2gis/design/engineering_workspace_gpkg.py',
                'fiberweave/engine/cad2gis/design/engineering_workspace_review.py',
                'fiberweave/engine/cad2gis/design/engineering_workspace_versioning.py',
                'fiberweave/engine/config/design/eja02_candidate_scoring_v1.yaml'
            )
        }
        foreach ($entry in $required) {
            if (-not $archive.GetEntry($entry)) { throw "Incomplete plugin archive: $entry" }
        }
        $metadataEntries = @(
            $archive.Entries | Where-Object {
                $_.FullName.EndsWith('metadata.txt', [StringComparison]::OrdinalIgnoreCase)
            }
        )
        if ($metadataEntries.Count -ne 1 -or
            $metadataEntries[0].FullName -ne 'fiberweave/metadata.txt') {
            $found = ($metadataEntries | ForEach-Object { $_.FullName }) -join ', '
            throw "Invalid plugin archive metadata layout: $found"
        }
    } finally { $archive.Dispose() }
    # The Python module, archive root and visible product share one identity.
    if ($ProductZipName -and (
        [IO.Path]::GetFileName($ProductZipName) -ne $ProductZipName -or
        [IO.Path]::GetExtension($ProductZipName) -ne '.zip'
    )) {
        throw 'ProductZipName must be a plain .zip filename.'
    }
    $productZipName = if ($ProductZipName) {
        $ProductZipName
    } elseif ($SourceOnly) {
        'FiberWeave-QGIS-source.zip'
    } else {
        'FiberWeave-QGIS.zip'
    }
    $productZipPath = Join-Path $outputRoot $productZipName
    Copy-Item -LiteralPath $zipPath -Destination $productZipPath -Force
    Write-Output $productZipPath
    Write-Output $zipPath
}
finally {
    $resolvedStage = [System.IO.Path]::GetFullPath($stageRoot)
    $resolvedOutput = [System.IO.Path]::GetFullPath($outputRoot)
    if ($resolvedStage.StartsWith($resolvedOutput, [System.StringComparison]::OrdinalIgnoreCase) `
        -and (Test-Path -LiteralPath $resolvedStage)) {
        Remove-Item -LiteralPath $resolvedStage -Recurse -Force
    }
}
