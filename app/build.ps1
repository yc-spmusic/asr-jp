# Rebuild the portable app from this repo.
#
#   powershell -ExecutionPolicy Bypass -File app\build.ps1
#
# Output: E:\_tools\asr-jp-dist\dist\音聲字幕化\  - copy that whole folder to
# any Windows machine with an NVIDIA GPU (or run on CPU, slowly).
#
# Models, CUDA DLLs, llama.cpp and ffmpeg are copied straight from the working
# install at E:\_tools\asr-jp into the output folder (robocopy skips files that
# are already there and unchanged, so a rebuild only rewrites the code). There
# is no separate payload copy any more.

$ErrorActionPreference = "Stop"
$Src  = $PSScriptRoot                         # app\ in the repo
$Work = "E:\_tools\asr-jp"                    # models + runtime (also used by Miu / bench; do not move)
$Dist = "E:\_tools\asr-jp-dist"               # build venv + output
$Venv = "$Dist\.venv"
$Out  = "$Dist\dist\音聲字幕化"
$Tmp  = "$Dist\build"

function Step($m) { Write-Host "`n=== $m ===" -ForegroundColor Cyan }
function Mirror($from, $to, [string[]]$extra) {
  robocopy $from $to @extra /NFL /NDL /NJH /NJS /R:1 /W:1 | Out-Null
  if ($LASTEXITCODE -ge 8) { throw "robocopy 失敗 ($LASTEXITCODE): $from -> $to" }
  $global:LASTEXITCODE = 0
}

Step "1. 環境檢查"
if (-not (Test-Path "$Venv\Scripts\pyinstaller.exe")) {
  throw "找不到建置環境 $Venv。建立後安裝: faster-whisper opencc-python-reimplemented requests fonttools brotli pyinstaller"
}
if (-not (Test-Path "$Work\models")) { throw "找不到 $Work\models,模型要從那裡取得" }
$FF = (Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet\Packages" -Recurse -Filter ffmpeg.exe -EA SilentlyContinue |
       Select-Object -First 1).DirectoryName
if (-not $FF) { throw "找不到 ffmpeg.exe (winget install Gyan.FFmpeg)" }
$snap = (Get-ChildItem "$Work\hfcache\hub\models--Systran--faster-whisper-large-v3\snapshots" -Directory |
         Select-Object -First 1).FullName
if (-not $snap) { throw "找不到 large-v3 模型快取" }
Write-Host "  OK"

Step "2. 單元測試"
$env:ASRJP_PAYLOAD = $Out; $env:PYTHONUTF8 = "1"; $env:PYTHONIOENCODING = "utf-8"
# cmd /c: PowerShell 5.1 turns a native program's stderr into errors under "Stop"
cmd /c "`"$Venv\Scripts\python.exe`" -W error::ResourceWarning -m unittest discover -s `"$Src\tests`" 2>&1" | Select-Object -Last 3
if ($LASTEXITCODE -ne 0) { throw "單元測試失敗" }

Step "3. PyInstaller"
Push-Location $Src
cmd /c "`"$Venv\Scripts\pyinstaller.exe`" --noconfirm --clean --distpath `"$Tmp\dist`" --workpath `"$Tmp\work`" build.spec 2>&1" |
  Select-String -Pattern "ERROR" | ForEach-Object { Write-Host "  $_" }
Pop-Location
$Built = "$Tmp\dist\音聲字幕化"
if (-not (Test-Path "$Built\音聲字幕化.exe")) { throw "PyInstaller 未產生執行檔" }
New-Item -ItemType Directory -Force -Path $Out | Out-Null
Mirror "$Built\_internal" "$Out\_internal" @("/MIR")
Mirror $Built $Out @("音聲字幕化.exe", "自我檢查.exe")
Write-Host "  OK"

Step "4. 模型與執行檔"
New-Item -ItemType Directory -Force -Path "$Out\bin", "$Out\fonts" | Out-Null
Mirror "$Work\models\anime-whisper-ct2-int8" "$Out\models\anime-whisper-ct2-int8" @("/E")
Mirror $snap "$Out\models\large-v3-ct2" @("/E")
Mirror "$Work\models\galtransl" "$Out\models\galtransl" @("/E")
Mirror "$Work\llamacpp" "$Out\bin" @("/E")
Mirror $FF "$Out\bin" @("ffmpeg.exe", "ffprobe.exe")
# llama.cpp ships cuBLAS but not cuDNN, which ctranslate2 needs for the
# Whisper encoder's convolutions. Take the versions already proven to work.
$torchlib = "$Work\.venv\Lib\site-packages\torch\lib"
Get-ChildItem $torchlib -Filter "cudnn*.dll" | ForEach-Object {
  if (-not (Test-Path "$Out\bin\$($_.Name)")) { [IO.File]::Copy($_.FullName, "$Out\bin\$($_.Name)") } }
# Copy-Item cannot read the Fonts shell folder; .NET can.
foreach ($f in @("NotoSansTC-VF.ttf", "NotoSansJP-VF.ttf")) {
  [IO.File]::Copy("C:\Windows\Fonts\$f", "$Out\fonts\$f", $true) }
Mirror "$Src\assets\covers" "$Out\covers" @("/MIR")
Copy-Item "$Src\dist_files\使用說明.txt" -Destination $Out -Force
$sz = (Get-ChildItem $Out -Recurse -File | Measure-Object Length -Sum).Sum
Write-Host ("  {0:N2} GB" -f ($sz / 1GB))

Step "5. 自我檢查"
Remove-Item Env:ASRJP_PAYLOAD
& "$Out\自我檢查.exe" check
if ($LASTEXITCODE -ne 0) { throw "自我檢查未通過" }

Write-Host "`n完成: $Out" -ForegroundColor Green
