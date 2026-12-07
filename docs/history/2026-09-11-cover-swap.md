---
title: 新增「更換封面」功能(已完成 MKV 換封面不重跑)
category: journal
tags: [asr-jp-dist, mkv, cover, feature]
sources: [asr-jp-dist]
summary: 音聲字幕化新增更換封面功能：只重做 MKV 畫面軌，音訊/字幕/字型串流複製並逐軌比對一致才覆蓋；GUI 按鈕、單張圖選擇、CLI cover 子指令。
provenance:
  extracted: 1.0
  inferred: 0.0
  ambiguous: 0.0
created: 2026-09-11T05:45:00Z
updated: 2026-09-11T05:45:00Z
---

## 變更
- `src/asrjp/media.py`：新增 `replace_cover()`（畫面軌以 libx264 重做，音訊/字幕/字型 `copy`；圖片 >1000px 自動縮、強制偶數尺寸），`_stream_md5` / `_count` / `_attachments` 驗證；`pick_cover()` 可接受單張圖片。
- `src/asrjp/pipeline.py`：新增 `find_mkvs()`、`recover()`（跳過 `_參考`、暫存目錄）。
- `src/asrjp/gui.py`：「單張圖…」按鈕、「更換封面」按鈕（確認對話框、可停止）。
- `src/run_cli.py`：`自我檢查.exe cover <資料夾> --covers <圖或資料夾>`。
- `dist_files/使用說明.txt`：新增說明段落。

## 關鍵決策
- 不用 `-shortest`：從 MKV 重新封裝時它會丟掉最後一句字幕（實測 17.64s 那句消失）。改用 `-t <原長度>` 限制圖片輸入。
- 覆蓋前驗證：軌數相同、音訊與每條字幕封包 MD5 相同、字型附件位元組相同；任一不符 → 原檔保留、回報失敗。

## 驗證
- 原始碼 CLI：4 個複製的 D:\Temp\MP3 MKV（含子資料夾、`_參考` 正確跳過）全部成功；前後截圖畫面不同。
- 打包版 `自我檢查.exe cover`（dist_staging）：資料夾隨機模式 2/2 成功。
- GUI 實例化：按鈕狀態切換正常。
- Fresh-context 審查（sonnet）：無資料毀損 bug；提出的字型未比對內容、無用 log 參數兩點已修。

## 部署
- 05:45 已換進 `dist\音聲字幕化`；舊版 exe 與 `_internal` 備份在 `dist\音聲字幕化\_old_20260911\`。
- 正式版 `自我檢查.exe cover`（內建 covers）實測 1/1 成功。

## 修正 06:55：畫面封包交錯
- 問題：複製的音訊封包立即可寫，x264 還在 lookahead，預設交錯讓約 27 s 音訊排在第一個畫面之前；ffprobe 預設探測 `pix_fmt=unknown / profile=unknown`（FFmpeg 系播放器會找不到畫面）。原驗證只比對音訊/字幕/字型，沒驗畫面可辨識，漏掉。
- 修正：`-max_interleave_delta 0`；覆蓋前新增「預設探測可讀出 pix_fmt」檢查。
- VLC 桌面版實測：修正前後都能解碼畫面、載入 libass 與內嵌字型；使用者回報的「VLC 無法顯示」尚未重現，待截圖。
- 已重新部署，並以 `高画質版.png` 重做使用者 4 個 MKV（E:\$cindin.bin\20260906\...\mp3），全部 High/yuv420p。

## 修正 07:28：新轉檔的封裝路徑（build_mkv）同步強化
- 使用者要求「打包的程式也要寫好」→ build_mkv 與 replace_cover 共用 `_picture_input` / `_picture_codec` / `_check_playable`。
- build_mkv：`-shortest` → `-t <音檔長度>`；加 `-max_interleave_delta 0`；封裝後檢查畫面可辨識、每條字幕封包數 = ASS Dialogue 行數，才覆蓋輸出。
- 新發現並修正：縮圖只把高度調偶數，奇數寬度（如 801px）的圖會讓 libx264 失敗（舊版也有此 bug）→ `scale='trunc(min(iw,1000)/2)*2':-2`。
- 驗證：jpg / png / 801×601 三種封面封裝成功；7/7 句三軌齊全、最後一句保留；21.6 分鐘長檔 copy/opus 各約 55 s、ffmpeg 峰值約 190 MB、長度一致；換封面回歸通過；正式版 exe 以奇數尺寸圖實測通過。Fresh-context 審查無 bug。
- 使用說明：移除「建議先縮到 1000 像素」，改為自動縮圖。

## 驗證 11:00：遊戲翻譯結束後
- `自我檢查.exe check` 全部通過（CUDA、兩個轉寫模型、ffmpeg、翻譯伺服器、fontTools）。
- `自我檢查.exe run` 端到端（20 秒 mp3）：轉寫 → 翻譯 → 封裝 → 整理全通過；MKV 畫面 High/yuvj420p、三軌字幕 5/5 句、結束後無殘留 llama-server。
- 已刪除 `_old_20260911` 備份與 `dist_staging`。

## 未完成
- 使用者回報 VLC 無法顯示的具體症狀未確認。
- `自我檢查.exe check` 尚未跑：它會佔用 port 8080，須等遊戲翻譯的 llama-server 結束後再跑。通過後可刪除 `_old_20260911` 與 `dist_staging`。
