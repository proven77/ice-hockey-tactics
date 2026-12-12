# 冰球專案進度盤點

盤點日期：2026-12-13。

| 階段 | 目前狀態 | 仍需確認的部分 |
| --- | --- | --- |
| 第一版分析、戰術板與防守量測 | 已有程式與既有實驗紀錄 | 本輪未重跑完整影片模型推論，不能據此新增偵測／追蹤準確率結論。 |
| 5.1–5.3 局部重繪實驗 | 已有輸入包、工作流與比較結果 | 舊 assistant 接點估計不是使用者驗收。 |
| 5.4 復盤介面與生成 | 已有實作與既有生成結果 | 新成圖仍須核對位置、人物與原位修補。 |
| 5.4.7 既有成圖人工驗收 | 已實作並重新通過工程驗證 | 本輪查詢兩個正式服務時，四張成圖皆 pending，使用者採用數為 0。 |
| 後續生成改善 | 依實際人工結果決定 | 多候選、定位修正與背景改善仍需先判明主要失敗原因。 |

## 本輪重新驗證

- `test_tactics`、`test_what_if`、`test_shot_lane`、`test_review_redraw`、`test_human_review` 共 24 項通過。
- `defense_review/review.js` 與 `verify_review_archive.mjs` 通過 Node 語法檢查。
- `verify_review_archive.py verify`：四張既有圖完整性、圖片變更使舊驗收失效、錯誤落點與舊 revision 拒絕、紀錄重新讀取，全部通過。合成資料使用隔離目錄。
- `verify_review_artifacts.py`：18 組圖片／報告與四支 MP4 通過；每支影片完整解碼 90 幀，並與同目標重新渲染結果比對。
- 正式 API `:8765/archive` 與 `:8770/archive` 均為非測試模式，各有兩張可載入圖片；查詢時都尚無人工決定。

本輪修正驗證腳本的一項存檔問題：`--output` 指向尚不存在的父目錄時，完成檢查後會因無法寫入報告而失敗。現在會先建立目錄；以新的巢狀路徑實測存檔成功。

報告位於 `output-videos/continuation-audit-2026-12-13/archive-integrity.json` 與 `new-report-folder/artifact-verification.json`。本輪沒有重新生成圖片，也沒有修改正式人工驗收決定。

## 接續順序

先依 [人工驗收說明](TACTICS_HUMAN_REVIEW.md) 完成四張圖的接點、人物與原位修補檢查。待有實際失敗分類後，再選定下一段生成改善；工程測試通過不會自動完成品質驗收。各階段原理與歷史實驗見 [重繪計畫](TACTICS_PLAYER_REDRAW_PLAN.md) 與 [第一版說明](TACTICS_V1.md)。
