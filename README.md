# asr-jp

日語音聲轉繁中字幕與 MKV 封裝工具（GUI 可攜版與命令列）；模型與執行環境在 E:\_tools\asr-jp（領域 asr-jp）。規範見 `AGENTS.md`；全域規範鏡像在 `.governance/`（唯讀）。

## 結構

| 路徑 | 內容 |
|---|---|
| `app/src/asrjp/` | 可攜版程式（GUI `run_gui.py`、命令列 `run_cli.py`） |
| `app/tests/` | 單元測試 |
| `app/build.ps1` | 建置可攜版到 `E:\_tools\asr-jp-dist\dist\音聲字幕化\` |
| `app/dist_files/使用說明.txt` | 隨成品附的說明 |
| `legacy/` | 9 月原型命令列腳本，AI 直接下指令時用 |
| `docs/decisions.md` | 模型分工、封面規則、效能嘗試的理由與數據 |
| `docs/history/` | 舊的工作紀錄 |

## 機器上的位置（不要搬）

- `E:\_tools\asr-jp\`：模型、`.venv`、`hfcache`、`pythons`。Miu 的 miu-transcribe 用它的 `.venv` 和 `hfcache`，SPM-Note Roll Call 的 bench 用它的 `pythons`。
- `E:\_tools\asr-jp-dist\`：建置用 `.venv` 和成品 `dist\`。

## 常用指令

```powershell
# 單元測試（ASRJP_PAYLOAD 指向成品資料夾，借用裡面的 ffmpeg 與字型）
$env:ASRJP_PAYLOAD='E:\_tools\asr-jp-dist\dist\音聲字幕化'; $env:PYTHONUTF8='1'
E:\_tools\asr-jp-dist\.venv\Scripts\python.exe -m unittest discover -s app/tests

# 重建可攜版（含單元測試與自我檢查）
powershell -ExecutionPolicy Bypass -File app\build.ps1

# 成品命令列
& 'E:\_tools\asr-jp-dist\dist\音聲字幕化\自我檢查.exe' run "D:\音檔資料夾" --ext .mp3

# 舊命令列（原型）
& legacy\run.ps1 legacy\asr_v2.py --src <音檔資料夾> --out <輸出> --ext .wav
```
