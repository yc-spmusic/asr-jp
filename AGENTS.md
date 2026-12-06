# asr-jp — 專案規範

> 專案 agent 可改此檔，但只能收緊全域規範，不能放寬（policy §規範分層）。
> 全域規範鏡像在 `.governance/`，由 sync-mirrors 更新，不手改。

領域：asr-jp　區域：local　建立：2026-12-06　套用的全域規範 commit：b3692a9bbf56

## 範圍

日語音聲轉繁中字幕與 MKV 封裝工具（GUI 可攜版與命令列）；模型與執行環境在 E:\_tools\asr-jp

## 危險區（ask-first）

動之前要先問擁有者的東西（正式環境、資料、金流、對外網域、憑證）。目前尚未列出；發現一項就加一項。

## 因地制宜規則

只寫這個專案獨有、且比全域更嚴的規則。沒有就留空，不要複製全域規則。

## 怎麼驗證

- 現況：`node ~/scripts/governance/map.mjs .`，再跑 `.agents/manifest.json` 的 `status` 指令。
- 完工：`node ~/scripts/governance/closeout-check.mjs`。
- 專案自己的測試與檢查指令寫進 manifest 的 `check`。
