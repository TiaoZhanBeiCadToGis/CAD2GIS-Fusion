[CmdletBinding()]
param(
    [ValidateSet('qwen3:0.6b','qwen3:1.7b','qwen3:4b','qwen3:8b')]
    [string]$Model = 'qwen3:4b',
    [switch]$Download,
    [switch]$CheckOnly,
    [string]$RuntimeRoot = ''
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path $PSScriptRoot -Parent
$runtime = if ($RuntimeRoot) {
    [System.IO.Path]::GetFullPath($RuntimeRoot)
} else {
    Join-Path $projectRoot 'tools\ollama'
}
$localExe = Join-Path $runtime 'ollama.exe'
$exe = $null
if (Test-Path -LiteralPath $localExe -PathType Leaf) {
    $exe = $localExe
} else {
    $existing = Get-Command ollama -ErrorAction SilentlyContinue
    if ($existing) { $exe = $existing.Source }
}

if ($CheckOnly) {
    $modelState = 'NOT_FOUND'
    $modelDigest = $null
    if ($exe) {
        try {
            $existingTags = Invoke-RestMethod 'http://127.0.0.1:11434/api/tags' -TimeoutSec 2
            $existingModel = $existingTags.models | Where-Object { $_.name -eq $Model } | Select-Object -First 1
            if ($existingModel) {
                $modelState = 'INSTALLED'
                $modelDigest = $existingModel.digest
            }
        }
        catch {}
    }
    [ordered]@{
        mode = 'CHECK_ONLY'
        model = $Model
        ollama_state = if ($exe) { 'INSTALLED' } else { 'NOT_FOUND' }
        model_state = $modelState
        model_digest = $modelDigest
        download_requested = [bool]$Download
    } | ConvertTo-Json -Compress
    exit 0
}

if (-not $exe) {
    if (-not $Download) {
        throw 'Ollama was not found. Use -Download on first setup.'
    }
    New-Item -ItemType Directory -Path $runtime -Force | Out-Null
    $archive = Join-Path $runtime 'ollama-windows-amd64.zip'
    Invoke-WebRequest 'https://github.com/ollama/ollama/releases/latest/download/ollama-windows-amd64.zip' -OutFile $archive
    Expand-Archive -LiteralPath $archive -DestinationPath $runtime -Force
    if (-not (Test-Path -LiteralPath $localExe -PathType Leaf)) {
        throw 'The official Ollama archive does not contain ollama.exe.'
    }
    $exe = $localExe
}

try {
    $null = Invoke-RestMethod 'http://127.0.0.1:11434/api/tags' -TimeoutSec 2
}
catch {
    $env:OLLAMA_HOST = '127.0.0.1:11434'
    $env:OLLAMA_NO_CLOUD = '1'
    if ([System.IO.Path]::GetFullPath($exe).StartsWith([System.IO.Path]::GetFullPath($runtime), [System.StringComparison]::OrdinalIgnoreCase)) {
        $env:OLLAMA_MODELS = Join-Path $runtime 'models'
    }
    Start-Process -FilePath $exe -ArgumentList 'serve' -WindowStyle Hidden
    $ready = $false
    for ($attempt = 0; $attempt -lt 30; $attempt++) {
        Start-Sleep -Seconds 1
        try {
            $null = Invoke-RestMethod 'http://127.0.0.1:11434/api/tags' -TimeoutSec 1
            $ready = $true
            break
        }
        catch {}
    }
    if (-not $ready) { throw 'Ollama did not become ready within 30 seconds.' }
}

if ($Download) {
    New-Item -ItemType Directory -Path $runtime -Force | Out-Null
    $pullLog = Join-Path $runtime 'ollama-pull.log'
    $pullErrorLog = Join-Path $runtime 'ollama-pull-error.log'
    $pullProcess = Start-Process -FilePath $exe -ArgumentList @('pull', $Model) `
        -WindowStyle Hidden -Wait -PassThru `
        -RedirectStandardOutput $pullLog -RedirectStandardError $pullErrorLog
    if ($pullProcess.ExitCode -ne 0) {
        throw "Model download failed with exit code $($pullProcess.ExitCode). Read $pullErrorLog."
    }
}
$tags = Invoke-RestMethod 'http://127.0.0.1:11434/api/tags'
$installed = $tags.models | Where-Object { $_.name -eq $Model } | Select-Object -First 1
if (-not $installed) { throw "Model is not installed. Run this script with -Model $Model -Download." }

$body = @{
    model = $Model
    stream = $false
    think = $false
    format = @{
        type = 'object'
        additionalProperties = $false
        required = @('ready')
        properties = @{ ready = @{ type = 'boolean'; const = $true } }
    }
    messages = @(@{ role = 'user'; content = 'Return {"ready":true}' })
    options = @{ num_predict = 16; num_ctx = 4096; temperature = 0; seed = 42 }
    keep_alive = '10m'
} | ConvertTo-Json -Depth 8
$answer = Invoke-RestMethod 'http://127.0.0.1:11434/api/chat' -Method Post -ContentType 'application/json' -Body $body -TimeoutSec 180
try { $probe = $answer.message.content | ConvertFrom-Json }
catch { throw 'The model response is not valid JSON.' }
if ($probe.ready -ne $true) { throw 'The model did not return ready=true.' }

[ordered]@{
    mode = 'READY'
    model = $Model
    digest = $installed.digest
    actual_inference = $true
    response = $probe
} | ConvertTo-Json -Depth 5 -Compress
