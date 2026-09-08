[CmdletBinding()]
param([ValidateSet('qwen3:0.6b','qwen3:1.7b','qwen3:4b','qwen3:8b')][string]$Model='qwen3:1.7b', [switch]$Download)
$ErrorActionPreference='Stop'
$projectRoot = Split-Path $PSScriptRoot -Parent
$runtime = Join-Path $projectRoot 'tools\ollama'
$exe = Join-Path $runtime 'ollama.exe'
if (-not (Test-Path -LiteralPath $exe)) {
    $existing = Get-Command ollama -ErrorAction SilentlyContinue
    if ($existing) { $exe=$existing.Source }
    elseif ($Download) {
        New-Item -ItemType Directory -Path $runtime -Force | Out-Null
        $archive = Join-Path $runtime 'ollama-windows-amd64.zip'
        Invoke-WebRequest 'https://github.com/ollama/ollama/releases/latest/download/ollama-windows-amd64.zip' -OutFile $archive
        Expand-Archive -LiteralPath $archive -DestinationPath $runtime -Force
    } else { throw '未找到 Ollama。首次使用加 -Download 下载官方运行时与模型。' }
}
try { $null=Invoke-RestMethod 'http://127.0.0.1:11434/api/tags' -TimeoutSec 2 }
catch {
    $env:OLLAMA_HOST='127.0.0.1:11434'
    $env:OLLAMA_NO_CLOUD='1'
    if ($exe.StartsWith($runtime)) { $env:OLLAMA_MODELS=Join-Path $runtime 'models' }
    Start-Process -FilePath $exe -ArgumentList 'serve' -WindowStyle Hidden
    for ($attempt=0;$attempt -lt 30;$attempt++) {
        Start-Sleep -Seconds 1
        try { $null=Invoke-RestMethod 'http://127.0.0.1:11434/api/tags' -TimeoutSec 1;break } catch {}
    }
}
if ($Download) { & $exe pull $Model; if ($LASTEXITCODE -ne 0) { throw '模型下载失败' } }
$tags=Invoke-RestMethod 'http://127.0.0.1:11434/api/tags'
if ($Model -notin $tags.models.name) { throw "模型未安装，运行本脚本 -Model $Model -Download" }
$body=@{model=$Model;stream=$false;think=$false;format='json';messages=@(@{role='user';content='Return {"ready":true}'});options=@{num_predict=16;num_ctx=4096};keep_alive='10m'} | ConvertTo-Json -Depth 6
$answer=Invoke-RestMethod 'http://127.0.0.1:11434/api/chat' -Method Post -ContentType 'application/json' -Body $body -TimeoutSec 180
try { $probe = $answer.message.content | ConvertFrom-Json } catch { throw '模型响应不是有效 JSON，尚未通过启动自检' }
if ($probe.ready -ne $true) { throw '模型未返回 ready=true，尚未通过启动自检' }
Write-Host "本地模型实际推理通过：$Model $($answer.message.content)"
