# run_folder.ps1 <audio folder> [ext]
# ASR + translate, writing .srt/.lrc/.zh.srt/.bilingual.srt beside the audio
# so players auto-load them by matching basename.
param(
  [Parameter(Mandatory=$true)][string]$Folder,
  [string]$Ext = ".mp3,.wav"
)
$Root = "E:\_tools\asr-jp"
$ErrorActionPreference = "Stop"
if (-not (Test-Path $Folder)) { Write-Output "ERROR: no such folder: $Folder"; exit 1 }

Write-Output "=== STAGE 1: ASR -> $Folder ==="
Get-Process llama-server -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep -Seconds 3
& "$PSScriptRoot\run.ps1" "$PSScriptRoot\asr_v2.py" --src $Folder --out $Folder --ext $Ext
if ($LASTEXITCODE -ne 0) { Write-Output "ERROR: ASR failed"; exit 1 }

Write-Output "=== STAGE 2: llama-server on GPU ==="
$env:PATH = "$Root\llamacpp;" + $env:PATH
Start-Process -WindowStyle Hidden -FilePath "$Root\llamacpp\llama-server.exe" -ArgumentList @("-m","$Root\models\galtransl\Galtransl-v4-4B-2601-Q5_K_S.gguf","-c","4096","-ngl","99","--host","127.0.0.1","--port","8080")
$ok = $false
foreach ($i in 1..90) { Start-Sleep -Seconds 2; try { if ((Invoke-RestMethod -Uri "http://127.0.0.1:8080/health" -TimeoutSec 3).status -eq "ok") { $ok = $true; break } } catch {} }
if (-not $ok) { Write-Output "ERROR: llama-server not healthy"; exit 1 }
Write-Output "llama-server healthy"

Write-Output "=== STAGE 3: translate ==="
foreach ($f in Get-ChildItem $Folder -Filter *.srt | Where-Object { $_.Name -notmatch '\.(zh|bilingual)\.srt$' } | Sort-Object Name) {
  $base = Join-Path $Folder $f.BaseName
  if (Test-Path "$base.zh.srt") { Write-Output "skip (done): $($f.BaseName)"; continue }
  Write-Output "=== $($f.BaseName) ==="
  & "$PSScriptRoot\run.ps1" "$PSScriptRoot\translate_v2.py" $f.FullName $base
}

Write-Output "=== STAGE 4: release GPU ==="
Get-Process llama-server -ErrorAction SilentlyContinue | Stop-Process -Force
Write-Output "FOLDER COMPLETE"
