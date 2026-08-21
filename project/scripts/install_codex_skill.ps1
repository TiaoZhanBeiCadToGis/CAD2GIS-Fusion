param(
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
$repoRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).Path
$source = (Resolve-Path -LiteralPath (Join-Path $repoRoot 'skills\cad2gis-semantic-enrichment')).Path
$codexRoot = Join-Path $env:USERPROFILE '.codex\skills'
$target = Join-Path $codexRoot 'cad2gis-semantic-enrichment'

if ((Test-Path -LiteralPath $target) -and -not $Force) {
    throw "Skill already exists at $target. Re-run with -Force to refresh it from the repository."
}

New-Item -ItemType Directory -Path $codexRoot -Force | Out-Null
if (Test-Path -LiteralPath $target) {
    $resolvedTarget = (Resolve-Path -LiteralPath $target).Path
    $resolvedCodexRoot = (Resolve-Path -LiteralPath $codexRoot).Path
    if (-not $resolvedTarget.StartsWith($resolvedCodexRoot, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Refusing to replace a target outside the Codex skills directory: $resolvedTarget"
    }
    Remove-Item -LiteralPath $resolvedTarget -Recurse -Force
}
Copy-Item -LiteralPath $source -Destination $target -Recurse

Write-Host "Installed cad2gis-semantic-enrichment"
Write-Host "  source: $source"
Write-Host "  target: $target"
Write-Host 'Restart the Codex task, then invoke $cad2gis-semantic-enrichment.'
