$ErrorActionPreference = "Stop"

$ProjectDir = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $ProjectDir

$VenvDir = Join-Path $ProjectDir ".venv"
$Python = Join-Path $VenvDir "Scripts\python.exe"

if (-not (Test-Path -LiteralPath $Python)) {
    Write-Host "[1/3] Creating project virtual environment..."
    python -m venv $VenvDir
}

Write-Host "[2/3] Installing project dependencies..."
& $Python -m pip install -r "requirements-dev.txt" -r "requirements-llm.txt" -r "requirements-api.txt"

Write-Host "[3/3] Installing CAD2GIS-Fusion in editable mode..."
& $Python -m pip install -e . --no-deps

Write-Host "Setup complete. Run: powershell -ExecutionPolicy Bypass -File .\scripts\run_demo.ps1"
