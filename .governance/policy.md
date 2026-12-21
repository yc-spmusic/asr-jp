# SPM 共用工作規範

版本＝agent-scripts main 的 commit SHA，沒有版本號。這份文件是跨機器、跨 AI 的規範正本，由 agent-scripts Git repo 維護；安裝副本或匯出包不可各自修改。

每段只寫三件事：**目標**（要達成的結果）、**驗證**（哪個結果檢查看得出有沒有達成；`health.mjs` 結尾的目標表列出每個目標現況）、**限制**（做錯救不回、會花錢、會對外或會漏秘密，所以事前就不能做的事）。怎麼做是工具與手冊的事：指令與步驟在 `workflows/howto.md` 的同名段落，按需讀。共用的做法照手冊走（設計原則 5）；個別步驟不檢查，結果不對才算違規。

## 目的與責任

先理解結果再自己查證、實作、收尾；只有缺必要資訊、超出授權或有不可替代的取捨才問。模型分工見 vault 的 `discipline/01-model-dispatch.md`；卡住時讀 `discipline/00-when-stuck.md`。

## 設計原則

1. **驗結果，不驗流程。** 檢查看世界的狀態（主線綠不綠、秘密在不在檔案裡、工作推上去沒），不看 agent 有沒有照步驟做；說不出結果檢查的規則是刪除候選（`coverage`）。
2. **狀態查、知識寫。** 會變的事實由查詢腳本產生（`.agents/manifest.json` 的 `status`），不寫進文件。
3. **一條規則一個家，其他地方只放指標。** 退役的說法登記在 `governance/retired.json`，`lint.mjs` 掃描。
4. **事前擋只放在伺服器端或權杖權限。** 本機 hook 只防手滑、指路；可以還原的事用事後檢查＋還原。
5. **共用的事走同一條路。** 交接、開工交件、通知、戶籍這類多個 agent 共用的做法照手冊走；覺得做法不好就改手冊，不各自發明新辦法。不用關卡逼，由結果檢查與抽查看。
6. **流程重量跟著改動走。** 分小改動、一般、動到邊界三級（手冊 §開始工作）；流程比工作重是規則的錯，改規則。

## 修改流程（改規範本身時）

目標：規範只有一份正本，改了就在每台機器、每個 AI 入口與每個 repo 鏡像生效。
驗證：health `entries`、`hooks`、`hooks-retired`、`lint`、`coverage`、`rules-size`。
限制：入口檔（`~/AGENTS.md`、`~/.claude/CLAUDE.md`、`~/.codex/AGENTS.md`、`~/.gemini/GEMINI.md`、`~/.config/opencode/AGENTS.md`）是產生檔，不手改。

## CI

目標：主線隨時可用，測試不花雲端額度。
驗證：health `full-check`（主線完整套件最近一次通過）、`ci-policy`（自動觸發的 workflow 都經擁有者核准登記）。

## GitHub API 額度

目標：全帳號共用的 REST 額度（每小時 5000 次）不被用光，合併、交件、核可不因此一起卡住。
驗證：health `github-quota`。
限制：撞到限流就停掉所有 gh 呼叫等重置，不重試硬撞；擋合併的檢查一律保守擋下。

## 新專案與孤兒專案

目標：每個專案與資源都有戶籍，沒有無主目錄。
驗證：health `manifest`、`registry`、`projects`、`workspace`、`workspace-temp`、`workspace-remote`、`drift`。

## 通訊埠

目標：服務不撞埠。host 埠區段：NAS 網站 18000–18999（僅 127.0.0.1＋DSM 反代）、hub 9000–9099、NAS 其他 8700–8999、本機常駐 47000–47999、dev／staging 8000–8099。
驗證：health `ports`。

## Node 版本

目標：專案指定的 Node 不低於 26（CI、Dockerfile、compose、engines、.nvmrc）；下限與例外只登記在 `health.json` 的 `nodeFloor`。
驗證：health `node-floor`、`node-floor-stale`。

## 本機排程與彈窗

目標：任何腳本、hook、排程或測試都不在這台機器開出看得見的終端機視窗；每個排程都登記在 `Story-Path-Music/YC-studio-services`。
驗證：health `schedules`、`schedules-sources`、`schedules-drift`、`hide-scan`、`hide-scan-budget`、`gh-telemetry`。
限制：寫入工作排程器只有擁有者要求才做；Miu 掉線由 `Claude-Telegram-Watchdog` 重啟，其餘一律經擁有者確認。

## 規範分層

目標：全域規則只在本文件與 `workflows/`；專案入口只放專屬限制（只能加嚴）與正本連結；秘密值不在任何 repo、日誌、vault 或對話。
驗證：health `entries`、`hooks`；秘密：health `secrets`。
限制：不讀出秘密值；不主動在子目錄新增 AGENTS／CLAUDE／GEMINI。

## 雲端與各 repo 的規範來源

目標：各 repo 的 `.governance/` 唯讀鏡像等於正本，雲端 session 與 CI 照最新規範工作。
驗證：health `mirror`、`mirror-state`、`mirror-sync`；損壞或未對照＝規範未驗證，不得當成已遵守。

## 開始工作

目標：session 之間不互撞、不重做，工作隨時可由別人接手；手上的工作由有上下文的 session 一次做完，需要才交給別的 session。
驗證：health `worktrees`（主線工作目錄乾淨、worktree 放對位置）；沒推上去的工作：health `unpushed`；Miu 相關的 GitHub 內容沒有信箱、電話樣式：health `miu-privacy`（人名、信件內容抓不到，靠寫的人用代稱）。
限制：不改別的 session 正在改的工作樹，不終止別人的程序；跨 session 只走 GitHub 是為了工程工作，個人助理 Miu 是例外：Miu 的待辦、交辦與擁有者的私人資料不進 GitHub（Issue、PR、留言都算），只存在 Miu 本機（登記在 Miu 的任務庫，會自動執行的照憲法原則 7 另行登記）；寫 `miu-assistant` 的 Issue／PR 只寫程式與重現步驟，信箱、電話、人名、信件內容用代稱（憲法責任表「個人助理」列、原則 4；擁有者 2026-12-14）；動到系統邊界（組織、Hub、平台、worker、知識、權限）先讀 `spm-architecture` 的 `v3.2/憲法.md`。

## 證據與完成

目標：「完成」是正式環境看得到預期結果，不是程式合併、測試過（擁有者 2026-12-22，spm-agent-platform#359 D1；憲法目的 4「每個 agent 有成品、驗收」、原則 15）。三種狀態分開：已合併（程式進主線、測試過，Issue 開著）；已上線（部署了、開關打開了，Issue 開著、標「觀察中」並寫明哪一天驗）；完成（正式環境出現預期結果，證據貼在 Issue，而且這個結果已登記成每天檢查）。只有「完成」才能關 Issue。
驗證：health `outcome-evidence`（近 14 天以 completed 關閉、卻沒有「成果證據」留言的 Issue）、`full-check`；關了但沒有任何合併指到的 Issue：health `unpushed`。
限制：
- 開關關著、等擁有者、等別的 session，都不算完成：Issue 留著，標「等擁有者」或「卡住」。
- 一個 Issue 列了多步，只要有一步沒做就不能關；要分出去的步驟，先開新 Issue 並把連結貼上，才能關原單。
- 每個 Issue 與 PR 都要有「成果檢查」一節（與規格／修法／相依／驗證並列）：在正式環境看什麼才知道有用、去哪裡看（哪張表、哪個頻道、哪個指標）、多久應該出現一次。寫不出成果檢查的功能先不做。
- 證據來自檢查，不是提案者宣稱（憲法第 15 條）：關單前留一則含「成果證據」的 Issue 留言（`gh-collab-global.mjs checkpoint --issue N --done "成果證據：…"`），貼檢查產生的紀錄、訊息或指標，並說明已登記的每日檢查。
- 沒跑過的驗證不得寫成通過；提案者不能自己驗收：小改動由測試驗收，一般以上由獨立的 session（fresh context）審原始 diff（擁有者 2026-11-26 決定；agent-scripts 的 PR 由交件時的架構獨立判定執行）。

## 授權與 Git

目標：主線只進兩種變更：合併不會自動生效、可由 agent 自行合併的（`self`；agent-scripts 依改到的檔案判：沒碰資安守門檔，或碰了但架構獨立判定合憲且沒有放寬守門，就是 self），或擁有者在 Telegram 核可卡同意過的（`owner`：正式上線、放寬資安守門、違憲的架構判定）；類別與資安守門檔清單（ownerPaths）登記在 `governance/merge-policy.json`（#415）。
驗證：health `mainline`（owner 類 PR 的合併者是 NAS 執行端或擁有者、主線沒有不經 PR 的 commit）、`merge-class`（沒有規則也沒有 manifest 宣告的 repo 的自動判斷結果，請擁有者核對）、`merge-policy-push`（self 類 repo 沒有推送就觸發的 workflow）、`gh-app-author`、`gh-app-installs`、`gh-app-broker`、`gh-shim-path`。
限制：不在聊天問合併同意，聊天回覆與轉述不算；owner 類由 NAS 合併執行端合併，本機只照 `ask-owner` 印出的指令做；架構判定「待擁有者決定」沒有放寬資安守門只提醒、不發卡，沒有判定也只提醒、不擋。

## 記憶、文件與交接

目標：換 session 或壓縮後，擁有者原話、待決定與進度都還在。
驗證：health `compact-handoff`。

## 變更收尾

目標：每個變更都能從 GitHub 找到做了什麼、為什麼、怎麼驗證。沒有 GitHub 遠端的專案才寫 `log/`。
驗證：`closeout-check.mjs`（commit 已推上 GitHub；無遠端專案驗 log）；health `unpushed`。

## 通知：Telegram 單一出口

目標：擁有者收得到完成與阻塞通知，而且只從 Telegram 收到。
驗證：health `notify`（agent-notify 送出失敗紀錄）。
限制：唯一出口是 `agent-notify.mjs`；完成只在最終回覆寫一行 `【完成】`，手動只發 `--kind blocker`。
