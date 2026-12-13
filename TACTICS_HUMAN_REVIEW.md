# 5.4.7｜既有成圖人工驗收

日期：2026-12-12。此階段完成人工驗收工具與工程驗證。**交付時四張 5.4 新成圖尚未經使用者人工驗收**；自動化測試只驗證操作、座標與紀錄儲存。

## 啟動與選取

沿用 Windows `cv`。在 repo 根目錄開兩個 PowerShell，各執行一個來源案例：

```powershell
$cvPy = Join-Path $env:USERPROFILE 'anaconda3\envs\cv\python.exe'
& $cvPy defense_review.py --case what_if_case.json --repair-run output-videos/whatif-defense-step1 --port 8765

# 另一個 PowerShell
$cvPy = Join-Path $env:USERPROFILE 'anaconda3\envs\cv\python.exe'
& $cvPy defense_review.py --case what_if_shot_case.json --repair-run output-videos/whatif-defense-step3-guided --port 8770
```

開啟 `http://127.0.0.1:8765`（150 幀）或 `http://127.0.0.1:8770`（592 幀），在頁首「5.4 成圖人工驗收」選擇結果，按「載入既有成圖」。每個關鍵幀各有兩張。這個入口讀取指定歷史檔案，無須 ComfyUI，不重新拖曳或產圖。

| 結果 | 來源幀／目標座標 (m，顯示取兩位) | seed |
| --- | --- | ---: |
| 開闊冰面 A | 150／(45.20, 15.70) | 105 |
| 開闊冰面 B | 150／(44.10, 16.30) | 105 |
| 球門前 A | 592／(53.40, 12.50) | 104 |
| 球門前 B | 592／(54.00, 13.10) | 104 |

完整座標保存在原報告中，不會四捨五入後找近似快取。頁首只列目前來源幀的結果；另一個來源請開對應連接埠。案例清單在 `review_archive_cases.json`，沿用 `output-videos/whatif-defense-step5-4/release-live-cold` 的四組下載檔及 `output-videos/defense-review-redraw` 中的原始輸入包。這些大型實驗資料沒有上傳 GitHub；缺檔或核對不符會顯示無法載入的原因。

## 建議核對順序

1. **先看乾淨成圖。** 載入時預設關閉分析標記與黃色指定接點，避免先被定位環引導。比較下方固定操作列中的原圖、即時預覽、姿態重繪，判斷生成是否有改善。
2. **標記指定承重腳。** 按「標記冰刀接點」，點影像或 3 倍放大區中冰刀與冰面相接的位置。沿用來源標註的承重腳；分辨不了哪隻腳或接點時保留待複核。可再開啟「顯示指定接點」看黃色目標與綠色人工標點的差異。
3. **檢查人物與球桿。** 核對肢體、裝備、透視與接地，確認合理才勾選「已確認人物與冰刀接地合理」。球衣號碼與圖案依原先決定不列為本輪條件。
4. **檢查原位修補。** 下方雙欄顯示來源原圖與目前成圖的同一原位區域，檢查原球員、球桿殘影、標線、擋板或冰面色差。選擇通過、有問題、看不清楚或尚未檢查。新位置若與原位裁切重疊，放大區也會包含移入的新人物，需搭配全圖判斷。
5. **留下決定。** 可填審查者與備註。採用時勾選「我已完成…核對」，再按「採用這張」；不採用時選問題分類，其他原因需填備註；無法確認時按「保留待複核」。
6. **等待已儲存，再下載。** 接點與欄位變動會儲存草稿，存檔期間暫停圖片與 JSON 下載以免輸出舊狀態。乾淨圖、分析圖與報告仍依目前選定畫面匯出。姿態圖的 JSON 包含這張生成圖的驗收紀錄；原圖及預覽不會冒用生成圖的採用狀態。

核對既有圖時「重繪 D1」暫停使用，避免誤生成另一張。若要測新位置，拖動戰術板或還原後即可回到原有生成流程。切前一幀、還原或載入另一張時，舊回應不會套到目前畫面。

## 三種證據與四種人工狀態

| 證據 | 能證明的事情 |
| --- | --- |
| 自動像素檢查 | 保護區、目標遮罩外及總編輯區外的變更均為 0。不能證明人物合理或修補區內品質良好。 |
| assistant 估計 | 舊實驗的接點估計及其來源。頁面的「套用 5.3 參考落點」屬於這類參考，不代表使用者已驗收。 |
| 使用者驗收 | 明確核對該張成圖後的決定。審查者、時間、圖片版本與判準一併保存。 |

| 狀態 | 意義 |
| --- | --- |
| 待人工驗收 `pending` | 尚未決定，或接點／檢查欄位修改後重新回到草稿。 |
| 採用 `accept` | 接點符合門檻、人物合理、修補通過且明確確認採用。 |
| 不採用 `reject` | 有可辨識問題，至少選一個原因。 |
| 待複核 `unclear` | 已看過但證據不足，可沒有接點。 |

採用須同時符合 ≤8 px 與 ≤0.20 m，且以 32 個方向估計 ±2 px 標點不確定度後沒有跨越門檻。此為第一輪估計規則，公尺誤差仍使用同幀 Homography，**不能視為外部真實冰場定位精度**。接點合格不會自動採用；人物合理性、原位修補與明確決定仍是必要條件。戰術上是否最佳站位另行評估，第 150 幀的射門量測依舊待確認。

## 紀錄與圖片如何綁定

`review_archive.py` 會核對目前來源幀、球員、校正、遮罩、完整目標、seed、輸入 SHA-256、實際生成工作流、原位合成與像素保護。下載的 `what-if.png` 必須與原始生成檔逐位元組一致。

`binding_hash` 包含結果 ID、圖片 SHA-256、原始生成身分、來源版本、完整目標、當前案例與 `criteria_version`。圖片或判準換版後得到不同識別，舊採用結果不會繼承。圖片、原始生成檔或來源不一致時拒絕載入；只有合法的新圖片版本才會建立新的待驗收紀錄。

紀錄預設保存在 `output-videos/defense-review-human/<binding_hash>/review.json`。每次儲存增加 revision、UTC 時間與歷程，並以暫存檔替換完成寫入。重開頁面或服務仍可讀取。同一服務的多分頁若基於舊 revision 存檔，回傳衝突；儲存失敗時暫停圖片／報告匯出。缺少欄位時依訊息補齊再試，版本衝突時則從清單重新載入同張圖再核對。不會自動覆蓋另一個分頁的新決定。

原始生成報告、5.3 assistant 估計與圖片均保留。可用 `--human-review-dir` 選擇不同紀錄目錄，`--archive-spec` 指定其他既有結果清單。

| JSON 欄位 | 用途 |
| --- | --- |
| `archive_id`、`binding_hash`、`image_sha256` | 精確識別這張圖與其來源。 |
| `human_review` | 決定、接點、人物／修補檢查、問題分類、備註、審查者、時間、revision 與歷程。 |
| `user_accepted` | 僅真正的使用者來源且明確採用時為 true。 |
| `historical_position_review` | 原先估計，保留參考但不冒用為新人工驗收。 |
| `historical_ui_display_seconds` | 原生成操作的歷史耗時，不當成此次讀取成圖的時間。 |

## 核心程式與 API

`human_review.py` 負責接點估計、採用條件、原子寫入、revision 衝突與審查歷程。`review_archive.py` 負責固定案例清單、檔案與來源核對、圖片綁定及報告組合。原有生成工作流與 `review_redraw.py` 保持原樣，人工驗收功能不需要重新生成既有圖片。

| 請求 | 用途 |
| --- | --- |
| `GET /archive` | 目前關鍵幀的成圖清單、可用狀態與使用者採用數。 |
| `GET /archive/result?id=...` | 完整來源、預覽報告、綁定識別與人工紀錄。 |
| `GET /archive/image?id=...&binding=...` | 指定圖片版本的原生成 PNG。 |
| `GET /archive/preview?id=...&binding=...` | 同落點的既有 OpenCV 預覽。 |
| `POST /archive/review` | 保存接點、檢查、決定；必須提供 binding_hash 及目前 revision。 |

## 工程驗證與人工驗收的界線

```powershell
& $cvPy -m unittest test_tactics test_what_if test_shot_lane test_review_redraw test_human_review
& $cvPy verify_review_archive.py verify
```

單元測試檢查草稿不會自動採用、採用前置條件、近門檻保留、不採用原因、歷程、衝突與合成測試來源。完整資料驗證會讀取四張真實輸出，但所有測試決定寫入隔離目錄；圖片變更與錯誤落點的測試只改動臨時副本。

瀏覽器測試用 `verify_review_archive.py serve-test --frame 150 --port 8891 --storage <新的測試目錄>` 與另一個 592／8892 服務，再執行 `node verify_review_archive.mjs <新的下載目錄> 8891 8892`。需先開啟 CDP 9234 的測試 Chrome。測試服務固定使用無法生成的 ComfyUI port 1，且畫面與紀錄都標為 `automated_ui_test`。即使測試點選採用，`user_accepted` 仍為 false，不算使用者驗收。一般操作請使用前述 `defense_review.py` 指令。

工具交付後的正式人工結果與落點重算見[專案審視與後續計畫](TACTICS_PROGRESS.md)。後續修改以本機正式紀錄為準。
