$ErrorActionPreference = "Stop"

$ProjectDir = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $ProjectDir

$Python = Join-Path $ProjectDir ".venv\Scripts\python.exe"
$Cad2Gis = Join-Path $ProjectDir ".venv\Scripts\cad2gis.exe"
$DemoBuilder = Join-Path $PSScriptRoot "make_demo_dxf.py"
$InputFile = Join-Path $ProjectDir "data\sample\synthetic_ftth.dxf"
$OutputDir = Join-Path $ProjectDir "data\output\synthetic_smoke"

if (-not (Test-Path -LiteralPath $Python) -or -not (Test-Path -LiteralPath $Cad2Gis)) {
    throw "Project environment is missing. Run scripts\setup.ps1 first."
}

Write-Host "[1/2] Generating the synthetic FTTH DXF..."
& $Python $DemoBuilder --output $InputFile

Write-Host "[2/2] Running DXF -> FTTH GIS -> GPKG/JSON/HTML..."
& $Cad2Gis $InputFile --crs "EPSG:3857" --output-dir $OutputDir --verbose

Write-Host "Demo complete. Open the output directory: $OutputDir"
