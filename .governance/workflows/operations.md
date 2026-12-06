# 運維專案流程

依據：同一版本的 `../policy.md`。運維手冊有 Git 正本；私人服務位址、登入及環境對應留在本機設定／私人記憶，不加入公開交付物。

1. 確認服務、環境、版本和依賴，實際讀取現況；不能以舊文件代替即時檢查。
2. 核對操作授權與專案限制。專案明訂的確認要求不能由通用流程取消。
3. 在 Issue 記錄要改什麼、影響範圍、備份／快照、回復方式、驗收和失敗時的回復條件。
4. 執行變更，保留操作前後證據。無 Git 的服務狀態用設定雜湊、映像／套件版本、備份識別和時間定位。
5. 驗證服務健康與使用者功能；程序存在、連線成功或 HTTP 200 都只能作為部分證據。
6. 由 fresh-context 驗證者檢查原始證據。失敗按預定條件回復，無法回復時明確停止並報告；不要把資料變更當成可用 Git revert 復原。
7. 結果與驗收寫在 Issue 留言（沒有 GitHub 遠端的專案寫 log），做必要專案同步，經單一通知責任方回報結果。

專案最少維護：服務與環境的查詢入口、專屬限制、備份／復原、操作與健康檢查、功能驗收、來源版本對應及紀錄落點。

若同一任務包含修改自製程式，程式內容走 `code.md`；部署採用該流程交付的確切版本。服務驗收不能由程式測試自動推定。

第一個流程試點選擇已有可驗證復原方法的低風險服務；不要為了測流程而無需求改動正式環境。WordPress、金流、不可逆資料遷移和另有明確確認要求的容器，保留各自專屬操作規範。

## 第二台電腦

全新的電腦一步裝好：Windows 點兩下 `setup.cmd`（會問工作資料夾），Linux 跑 `bash setup.sh <工作資料夾>`。兩個檔在 agent-scripts 根目錄，repo 是私有的，所以先在瀏覽器登入 GitHub 下載這個 repo 的 ZIP（或從主機複製這兩個啟動檔）。它會裝 Git／Node.js／GitHub CLI、登入 GitHub、把 agent-scripts 抓到 `<工作資料夾>/03-rules/agent-scripts`，再跑 `node install.mjs --workspace <工作資料夾>`（預設角色 work；已經抓好的電腦直接跑這支，重跑不會壞）：設定檔、`~/scripts` 連結、入口檔、hook、git 守門、憲法（`03-rules/spm-architecture`）、skill（`02-work/spm-agent-skills`）。不代做的：`telegram.env`、SSH 金鑰、筆記庫同步（Synology Drive 雙向同步到 `<工作資料夾>/01-personal/notes`）。工作機只放要做的專案；排程、鏡像同步、登記表與規範本身的修改留在主機。路徑一律由 `lib/machine.mjs` 算，不寫死磁碟代號或使用者名稱（測試會擋）。

## 公開服務的維護與公告

會中斷公開服務的操作（NAS 關機／重開、Hub 上線、網站發布）牽涉四樣東西，正本在不同地方。本節只寫關係；網域清單、監控編號以各正本為準。

| 東西 | 是什麼 | 何時用 | 正本 |
|---|---|---|---|
| 狀態頁 | `status.storypathmusic.com`，Better Stack 代管、不在 NAS 上；顯示各公開服務狀態與維護公告 | 每次都要，中斷前先發維護公告 | 項目以 Better Stack 為準；指令 spm-website-workflow `scripts/report-incident.mjs maintenance …`，說明 `.agents/shared/08-incident-reporting.md` |
| Cloudflare 維護頁 | Worker `nas-maintenance-page`，掛在 Cloudflare 路由上，主機不在也能顯示，頁面連回狀態頁；平常不掛 | 主機整台或某網域連不上（NAS 停機） | nas-ops `ops/cloudflare/maintenance-page/`（nas-ops#60；網域清單在 `wrangler.toml`） |
| 站內維護開關 | 網站自己回 503；目前只有 storypathmusic.com | 主機還在、只有該網站在切換（網站發布） | `report-incident.mjs maintenance schedule`（預設一起開） |
| 監控暫停 | Better Stack 的 monitor 與 heartbeat | 計畫內停機期間，避免記成事故 | 同狀態頁 |

順序：發公告並暫停監控 → 讓服務中斷（維護頁或站內開關）→ 確認服務恢復 → 撤維護頁或關開關 → 恢復監控、結束公告 → 在 Issue 留實際起訖時間。公告發不出去就不開始。

- 狀態頁的網域不可放進維護頁路由，否則維護時連公告都看不到。
- 同一網域下的子網域可能屬於不同的人：維護頁的完整品牌版只給 SPM 自己的站，其他各自顯示；狀態頁一個服務一列。
- 新增或移除公開服務要同步三處：DSM 反向代理、維護頁路由清單、狀態頁項目（監控名額有限，追蹤哪些由擁有者決定）。
- 這四樣目前是分開的指令；一個指令同步開關與「忘記做」的檢查在 nas-ops#63，落地後改寫本節。
