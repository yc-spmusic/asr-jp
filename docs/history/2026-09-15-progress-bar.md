---
title: 修正進度條只在檔案完成時才更新
category: journal
tags: [asr-jp-dist, gui, progress, fix]
sources: [asr-jp-dist]
summary: 音聲字幕化的進度條原本只在每個檔案完成後更新一次,長檔處理中看似卡住;改為檔案內逐段/逐句回報,等待階段顯示跑馬燈與狀態文字,跳過的檔案也推進進度。
provenance:
  extracted: 1.0
  inferred: 0.0
  ambiguous: 0.0
created: 2026-09-15T12:40:00Z
updated: 2026-09-15T12:40:00Z
---

## 問題
- `pipeline.run()` 只在 `asr.transcribe()` / `translate_srt()` 整檔結束後才呼叫 `progress`,第一個檔案處理中進度條停在 0、狀態空白。
- `translate_srt()` 已有逐句 `progress` 參數,但 pipeline 沒傳入。
- 翻譯/封裝階段已存在輸出的檔案 `continue` 跳過 `progress`,進度條停在上一階段的「轉寫 N/N」。
- 讀取長度、載入模型、啟動翻譯伺服器、產生字型、整理目錄時無任何狀態。

## 變更
- `src/asrjp/pipeline.py`:`progress(i, n, stage, j=0, m=0, unit="")`,`n == 0` 表示未知長度等待;每檔開始/結束、跳過的檔案、各等待階段都回報。`recover()` 同樣改為開始/結束各回報一次。
- `src/asrjp/asr.py`:`transcribe(..., step=None)`,回報解碼、載入模型、逐段落、時間校正。
- `src/asrjp/translate.py`:逐句回報(原為每 20 句,且未接上)。
- `src/asrjp/gui.py`:進度條以 1000 為刻度 `(i-1 + j/m)/n` 平滑前進;`n == 0` 切跑馬燈;狀態列顯示「轉寫  檔案 2/4 · 段落 7/14」;按停止後狀態保留「停止中」前綴;每次 drain 只繪製最新一筆進度。
- `run_cli.py` 未傳 progress,行為不變。

## 驗證
- 原始碼 45 秒測試片段 `pipeline.run` 全流程:42 個進度事件,轉寫 14 段逐段、翻譯 14 句逐句、各等待階段皆有;結果 轉寫/翻譯/MKV 各 1、無失敗。
- GUI 實例化餵事件:跑馬燈/確定模式切換、數值、狀態文字、停止前綴、完成後狀態「完成」皆正確。
- `build.ps1` 重新打包,自我檢查全部通過;打包版 `自我檢查.exe run` 測試片段成功;GUI exe 可啟動;PYZ 內模組確認含新程式碼。
- 已知:時間校正(載入 large-v3 起點模型)首次約 30 秒,期間顯示「時間校正…」但進度條不動。
