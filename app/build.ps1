# Rebuild the distributable from source.
#
#   powershell -ExecutionPolicy Bypass -File build.ps1
#
# Produces dist\音聲字幕化\ - copy that whole folder to any Windows machine.
# The payload (models, CUDA DLLs, ffmpeg, fonts) is assembled from the working
# install at E:\_tools\asr-jp; it is not rebuilt here.

$ErrorActionPreference = "Stop"
$Root = $PSScriptRoot
$Work = "E:\_tools\asr-jp"
$Out  = "$Root\dist\音聲字幕化"

function Step($m) { Write-Host "`n=== $m ===" -ForegroundColor Cyan }

Step "1. 環境檢查"
if (-not (Test-Path "$Root\.venv\Scripts\pyinstaller.exe")) {
  throw "找不到建置環境。先建立 .venv 並安裝: faster-whisper opencc-python-reimplemented requests nvidia-cublas-cu12 nvidia-cudnn-cu12 fonttools brotli pyinstaller"
}
if (-not (Test-Path $Work)) { throw "找不到工作安裝 $Work,payload 需要從那裡取得模型" }
Write-Host "  OK"

Step "2. 組裝 payload"
$P = "$Root\payload"
$FF = (Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet\Packages" -Recurse -Filter ffmpeg.exe -EA SilentlyContinue |
       Select-Object -First 1).DirectoryName
if (-not $FF) { throw "找不到 ffmpeg.exe,請確認已安裝" }

robocopy "$Work\models\anime-whisper-ct2-int8" "$P\models\anime-whisper-ct2-int8" /E /NFL /NDL /NJH /NJS /R:1 /W:1 | Out-Null
$snap = (Get-ChildItem "$Work\hfcache\hub\models--Systran--faster-whisper-large-v3\snapshots" -Directory | Select-Object -First 1).FullName
robocopy $snap "$P\models\large-v3-ct2" /E /NFL /NDL /NJH /NJS /R:1 /W:1 | Out-Null
robocopy "$Work\models\galtransl" "$P\models\galtransl" /E /NFL /NDL /NJH /NJS /R:1 /W:1 | Out-Null
robocopy "$Work\llamacpp" "$P\bin" /E /NFL /NDL /NJH /NJS /R:1 /W:1 | Out-Null
robocopy $FF "$P\bin" ffmpeg.exe ffprobe.exe /NFL /NDL /NJH /NJS /R:1 /W:1 | Out-Null

# llama.cpp ships cuBLAS but not cuDNN, which ctranslate2 needs for the
# Whisper encoder's convolutions. Take the versions already proven to work.
New-Item -ItemType Directory -Force -Path "$P\bin","$P\fonts","$P\covers" | Out-Null
Get-ChildItem "$Work\.venv\Lib\site-packages\torch\lib" -Filter "cudnn*.dll" |
  ForEach-Object { [System.IO.File]::Copy($_.FullName, "$P\bin\$($_.Name)", $true) }
foreach ($f in @("cublas64_12.dll","cublasLt64_12.dll")) {
  if (-not (Test-Path "$P\bin\$f")) {
    [System.IO.File]::Copy("$Work\.venv\Lib\site-packages\torch\lib\$f", "$P\bin\$f", $true) } }

# Copy-Item cannot read the Fonts shell folder; .NET can.
foreach ($f in @("NotoSansTC-VF.ttf","NotoSansJP-VF.ttf")) {
  [System.IO.File]::Copy("C:\Windows\Fonts\$f", "$P\fonts\$f", $true) }
robocopy "$Work\covers" "$P\covers" /NFL /NDL /NJH /NJS /R:1 /W:1 | Out-Null

$sz = (Get-ChildItem $P -Recurse -File | Measure-Object Length -Sum).Sum
Write-Host ("  payload {0:N2} GB" -f ($sz/1GB))

Step "3. PyInstaller"
Push-Location $Root
$env:PYTHONIOENCODING = "utf-8"; $env:PYTHONUTF8 = "1"
& "$Root\.venv\Scripts\pyinstaller.exe" --noconfirm --clean build.spec | Out-Null
Pop-Location
if (-not (Test-Path "$Out\音聲字幕化.exe")) { throw "PyInstaller 未產生執行檔" }
Write-Host "  OK"

Step "4. 掛上 payload"
foreach ($d in @("models","bin","fonts","covers")) {
  robocopy "$P\$d" "$Out\$d" /E /NFL /NDL /NJH /NJS /R:1 /W:1 | Out-Null }
Copy-Item "$Root\dist_files\使用說明.txt" -Destination $Out -Force -EA SilentlyContinue
$sz = (Get-ChildItem $Out -Recurse -File | Measure-Object Length -Sum).Sum
Write-Host ("  {0:N2} GB" -f ($sz/1GB))

Step "5. 自我檢查"
& "$Out\自我檢查.exe" check
if ($LASTEXITCODE -ne 0) { throw "自我檢查未通過" }

Write-Host "`n完成: $Out" -ForegroundColor Green
