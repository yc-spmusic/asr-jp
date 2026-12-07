# process_tree.ps1 <root>  - ASR every leaf audio folder, then translate all of
# them under a single llama-server session, then mirror subtitles into any
# sibling mp3/ folder so both formats auto-load.
param([Parameter(Mandatory=$true)][string]$Root, [string]$Ext = ".wav")
$T = "E:\_tools\asr-jp"
$log = "$T\tree.log"
function Log($m) { $l = "$(Get-Date -Format 'HH:mm:ss')  $m"; Write-Output $l; Add-Content -Path $log -Value $l -Encoding utf8 }

$rootFull = (Get-Item $Root).FullName
$dirs = @(Get-ChildItem $Root -Directory -Recurse) + @(Get-Item $Root) |
        Where-Object { $_.Name -ne "mp3" -or $_.FullName -eq $rootFull } |
        Where-Object { (Get-ChildItem $_.FullName -File -Filter "*$($Ext.Split(',')[0])" -ErrorAction SilentlyContinue).Count -gt 0 } |
        Sort-Object FullName
Log "found $($dirs.Count) folders holding $Ext files"

Log "=== STAGE 1: ASR ==="
Get-Process llama-server -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep -Seconds 2
foreach ($d in $dirs) {
  Log "ASR: $($d.Name)"
  & "$PSScriptRoot\run.ps1" "$PSScriptRoot\asr_v2.py" --src $d.FullName --out $d.FullName --ext $Ext
  if ($LASTEXITCODE -ne 0) { Log "ERROR: ASR failed in $($d.FullName)"; exit 1 }
}

Log "=== STAGE 2: llama-server (once) ==="
$env:PATH = "$T\llamacpp;" + $env:PATH
Start-Process -WindowStyle Hidden -FilePath "$T\llamacpp\llama-server.exe" -ArgumentList @("-m","$T\models\galtransl\Galtransl-v4-4B-2601-Q5_K_S.gguf","-c","4096","-ngl","99","--host","127.0.0.1","--port","8080")
$ok = $false
foreach ($i in 1..90) { Start-Sleep -Seconds 2; try { if ((Invoke-RestMethod -Uri "http://127.0.0.1:8080/health" -TimeoutSec 3).status -eq "ok") { $ok = $true; break } } catch {} }
if (-not $ok) { Log "ERROR: llama-server not healthy"; exit 1 }
Log "llama-server healthy"

Log "=== STAGE 3: translate ==="
foreach ($d in $dirs) {
  foreach ($f in Get-ChildItem $d.FullName -Filter *.srt | Where-Object { $_.Name -notmatch '\.(zh|bilingual)\.srt$' } | Sort-Object Name) {
    $base = Join-Path $d.FullName $f.BaseName
    if (Test-Path "$base.zh.srt") { continue }
    Log "translate: $($d.Name)\$($f.BaseName)"
    & "$PSScriptRoot\run.ps1" "$PSScriptRoot\translate_v2.py" $f.FullName $base
  }
}

Get-Process llama-server -ErrorAction SilentlyContinue | Stop-Process -Force
Log "=== TREE COMPLETE ==="
