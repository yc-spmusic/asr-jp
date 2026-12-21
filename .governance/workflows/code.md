# 程式專案流程

依據：同一版本的 `../policy.md`。本文件只定義共通流程；具體測試、分支與交付命令留在專案 repo。先判斷改動分級（`howto.md` §開始工作），再照對應的那一段走。

## 小改動

1. 開工作分支／worktree 改檔（主線上 commit 會被 git pre-commit 擋）。
2. 跑改到的測試，沒有對應測試就實際執行一次看結果。
3. 開 PR（內文一兩句寫改了什麼、怎麼驗的），自己合併。合併指令固定這一行（少了合併方式或沒釘 head 會被擋）：`gh pr merge <PR> --squash --match-head-commit "$(git rev-parse HEAD)"`。不必先開 Issue、不寫規格／修法／相依、不用獨立審查。

## 一般改動

1. 工作從 Issue 開始（範圍與完成標準寫在 Issue）；還沒要改檔就停在 Issue，整理、研究、排程不開分支也不開 PR。
2. 開工作分支／worktree（`gh-collab-global.mjs wt new --issue N`），用明確路徑暫存與提交，保留別人的修改。
3. 跑與變更相稱的測試；之後再改內容，重跑受影響的部分。
4. 由 fresh-context 驗證者檢查需求、diff 與原始證據，主代理作最終判斷。
5. 交件：`gh-collab-global.mjs plan`／`pr --ready` 開 PR，建議寫規格、修法、相依（相依＝要動的其他 repo、容器、服務、排程），並必寫「成果檢查」（正式環境看什麼、去哪看、多久出現一次；policy §證據與完成）；同一批 Issue 用一個 PR（`--issue N,M`），大型 Issue 分批用 `--partial`。驗證結果寫在 PR，不另寫 log。自己合併。

## 動到邊界

一般改動的全部，加上：先讀 `spm-architecture` 的 `v3.2/憲法.md`；交件時跑架構獨立判定；owner 類合併走擁有者核可卡（`ask-owner --pr N`）。若包含部署，把版本與驗收資訊交給運維路徑（`operations.md`）。

部署交接最少包含：任務識別、來源 PR、SHA 或映像 digest、目標環境、設定／資料相容性、前置操作、驗收方式和回復版本。

專案最少維護：repo／主線、測試命令、整合權限、部署交接入口。不要複製全域通知政策或模型分工。

不要把模擬測試當成真實遠端驗收；必要操作失敗不能宣告交件成功。
