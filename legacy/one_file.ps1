# one_file.ps1 <folder> <basename> <ext> <coversdir>  - ASR + translate + MKV for a single track
param([string]$Folder, [string]$Base, [string]$Ext = ".wav", [string]$Covers = "E:\_tools\asr-jp\covers")
$T = "E:\_tools\asr-jp"
Write-Output "=== ASR ==="
Get-Process llama-server -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep -Seconds 2
& "$PSScriptRoot\run.ps1" "$PSScriptRoot\asr_v2.py" --src $Folder --out $Folder --ext $Ext --only $Base
if ($LASTEXITCODE -ne 0) { Write-Output "ERROR: ASR failed"; exit 1 }
Write-Output "=== llama-server ==="
$env:PATH = "$T\llamacpp;" + $env:PATH
Start-Process -WindowStyle Hidden -FilePath "$T\llamacpp\llama-server.exe" -ArgumentList @("-m","$T\models\galtransl\Galtransl-v4-4B-2601-Q5_K_S.gguf","-c","4096","-ngl","99","--host","127.0.0.1","--port","8080")
$ok=$false; foreach ($i in 1..90) { Start-Sleep -Seconds 2; try { if ((Invoke-RestMethod -Uri "http://127.0.0.1:8080/health" -TimeoutSec 3).status -eq "ok") { $ok=$true; break } } catch {} }
if (-not $ok) { Write-Output "ERROR: llama-server not healthy"; exit 1 }
Write-Output "=== translate ==="
& "$PSScriptRoot\run.ps1" "$PSScriptRoot\translate_v2.py" (Join-Path $Folder "$Base.srt") (Join-Path $Folder $Base)
Get-Process llama-server -ErrorAction SilentlyContinue | Stop-Process -Force
Write-Output "=== MKV ==="
& "$PSScriptRoot\run.ps1" "$PSScriptRoot\make_mkv.py" --audio (Join-Path $Folder "$Base$Ext") --cover (Join-Path $Covers (Get-ChildItem $Covers -Filter *.jpg | Get-Random).Name) --out (Join-Path $Folder "$Base.mkv")
Write-Output "=== ONE FILE COMPLETE ==="
