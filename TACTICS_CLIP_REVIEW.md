# 冰球防守復盤 5.5–5.7

目前版本請先看 [5.8 操作說明](TACTICS_ASSIST.md)。啟動時加上 `--studio` 可在雙站位頁取得已備妥案例的合成和重繪。以下保留 5.5–5.7 的測量和操作紀錄。

2026-12-13，Windows `cv`。目前有兩個入口，依工作選用。

| 工作 | 程式 | 可用範圍 |
| --- | --- | --- |
| 從比賽影片選幀、換 D1、比較 A／B、看距離和射門線 | [clip_review.py](clip_review.py) | 讀取新的 [analyze.py](analyze.py) 輸出。保留原鏡頭人物，以標記表示假設位置。無需 ComfyUI。 |
| 比較同落點的 OpenCV 預覽和實際重繪球員 | [defense_review.py](defense_review.py) | 需要來源人物遮罩、保護區和姿態標註。目前生成限原有第 150、592 幀。新版人工核對入口使用第 592 幀的兩張結果。 |

## 先看一個實拍範例

在專案根目錄開 PowerShell。影片和模型準備見 [V1](TACTICS_V1.md)。本機已備妥以下輸出，缺少檔案才需跑推論。舊分析若沒有 `geometry.jsonl`，請指定新的輸出資料夾重跑，保留舊結果。

```powershell
$cvPy = Join-Path $env:USERPROFILE 'anaconda3\envs\cv\python.exe'
$env:YOLO_CONFIG_DIR = Join-Path $PWD 'all-runs\ultralytics-config'
New-Item -ItemType Directory -Force -Path $env:YOLO_CONFIG_DIR | Out-Null
$base = 'output-videos/defense-55-57'
if (-not (Test-Path "$base/snapshot")) {
    & $cvPy analyze.py input-videos/snapshot-demo.mp4 --team-a green --team-b white --output "$base/snapshot" --device 0 --imgsz 960 --rink-imgsz 640 --half
}
& $cvPy clip_review.py "$base/snapshot" --port 8780
```

開啟 [第 12 幀](http://127.0.0.1:8780/?example=12) 或 [第 827 幀](http://127.0.0.1:8780/?example=827)。範例使用原始影格 SHA-256、該次追蹤 ID 與偵測框比對。重跑模型後若任一項不同，介面會隱藏不相符的範例，仍可自行建立案例。來源搬移後可用 `--video` 指向相同影片。

1. 在左圖核對 D1，或點球員框／選單換人。原始冰刀初值取偵測框底邊中心。點「冰刀」後以承重腳冰刀與冰面接觸段中點修正。遮擋時請換可辨識影格。
2. 展開「校正與標點」檢查 H。若有可信局部校正，可貼上 3 × 3 JSON 矩陣。H 只對應當幀冰面，單一矩陣無法還原身體的 3D 姿勢。核對後勾選「已核對 D1 與校正」。
3. 點「冰球」和「門柱 × 2」分別指定球心及兩柱內緣接地點。選球門方向，核對後勾選「已核對冰球和門柱」。未勾選或幾何不符時仍能比較位移，角度欄保留待確認。偵測錯誤時可清除該項。保護區可用多邊形標記，幾何模式只排除接點落入保護區，不檢查整個身體或移動路徑。
4. 先指定 A，再選 B。可在戰術板點選或拖曳，字母以引線指向實際落點。切換 A／B 會更新角度與時間資訊。「清除 B」可只保留方案 A。畫面外或保護區內的落點會停用匯出，重新點選可修正。
5. 下載分析圖、案例 JSON 和當前方案的 3 秒戰術板 MP4。JSON 保存兩個方案及選取索引；重載須使用相同分析版本，確認欄位會重置。換幀會捨棄未匯出的站位。動畫顯示假設位移，其他球員固定。
6. 5.7 可輸入晚於關鍵幀的出手幀，按「檢視出手幀」核對。必須確認出手時間、D1 身分及區間內的校正才會估算。每個相鄰觀測須有同 ID 冰面位置，跳點超過 15 m/s 或缺幀會顯示未知。這沿用 V1 的跳點規則。

時間取幀差除以原片 FPS，假設固定幀率且沒有變速。直線距離除以可用時間得到最低平均速率。對照值取同一區間原分析逐幀框底點的累積距離除以時間。人工修正只適用於關鍵幀，請複核兩者的校正是否相容。ID 連續不保證身分正確，資料沒有涵蓋起始速度、加速度、轉向及碰撞。系統不輸出必然可達的結論。

## 5.6 實拍驗證

本次用既有上游球員與冰場模型，RTX 4060、FP16、球員輸入 960、冰場輸入 640。三段原影片都曾用於 V1，這次以不同關鍵幀測新流程。兩個可量測範例取自同一段 NHL 轉播的不同進攻，尚不能代表跨賽事效果。

| 片段 | 幀數 | 有 H | 冰球投影 | 控球未知 | 處理 FPS |
| --- | ---: | ---: | ---: | ---: | ---: |
| snapshot-demo.mp4 | 889 | 845 | 364 | 839 | 17.72 |
| edvinsson.webm | 541 | 344 | 57 | 537 | 16.94 |
| ferris.ogv | 211 | 0 | 0 | 211 | 27.15 |

| 案例 | 輸入與檢查 | 站位比較 |
| --- | --- | --- |
| 第 12 幀，白隊 ID 2 | 保留冰球偵測值，修正冰刀、門柱與 H。自動 H 投影門寬約 2.43 m，局部 H 約 1.86 m。 | A 移動 6.76 m，覆蓋 93.6%，封住中央。B 移動 6.40 m，覆蓋 23.3%，中央開放。 |
| 第 827 幀，白隊 ID 64 | 缺冰球偵測，依前後畫面人工估計球心，另修正冰刀、門柱與 H。門寬約 2.01 → 1.89 m。 | A 移動 8.06 m，覆蓋 93.6%，封住中央。B 移動 7.99 m，覆蓋 28.5%，中央開放。 |
| 第 829 幀、Edvinsson 第 192 幀 | 分別缺門柱與缺球。 | 可匯出幾何位移，沒有射門百分比。 |
| Ferris 第 48 幀 | 有冰球候選但沒有 H。 | 阻止量測和匯出，提示補校正。 |

兩組正例是人工建立的幾何假設，站位刻意拉開封線效果，沒有證據支持 D1 真能於出手前完成這麼大的移動。**實拍匯出沒有標記可信的出手幀**。另用 829→838 模擬 0.30 秒的輸入驗證介面，延長到 845 時因跳點回報未知。該測試不會寫入實拍報告。

### 重算校正

[第 12 幀標註](clip_example.json)和[第 827 幀標註](clip_example_827.json)記錄原始像素。以自動 H 為起點，使用兩個爭球圈中心、圈線半徑和球門線修正。兩門柱及另留出的四個圈線點沒有參與擬合。各幀最大留出徑向差約 0.048、0.049 m。這只檢查圈線徑向殘差，不能解讀成整片冰面的位置精度。

```powershell
& $cvPy fit_clip_rink.py "$base/snapshot" clip_example.json
& $cvPy fit_clip_rink.py "$base/snapshot" clip_example_827.json
```

新增標註可依照範例的 `frame`、`frame_sha256`、`side` 和 `calibration_notes` 建立 JSON。依冰場 y 軸由小到大排列兩個中心，每圈至少六個圈線點、另留兩點檢查，球門線至少兩點。程式依目前的 NHL 尺寸擬合。完全沒有初始 H 時需另給可用矩陣，不應套用其他影格的 H。

## 5.5 冰刀位置對照

[原始人工結果](TACTICS_PROGRESS.md)維持不變。用隱藏圖別、順序及落點的兩輪放大裁切，由代理估計承重冰刀可見接觸段中點。第 592 幀來源錨點從 (1047, 454) 改為 (1049.5, 456.1)，第 150 幀從 (940, 542) 改為 (940.1, 544.5)。這兩組只對應指定來源，沒有全域位移修正。四個落點重新建立輸入包，僅第 592 幀再跑兩張 ComfyUI，保留相同目標及 seed 104，沒有加冰刀像素鎖。

| 第 592 幀 | 舊預覽 → 新預覽 | 舊重繪 → 新重繪 | 指定覆蓋 → 新重繪估計接點重算 |
| --- | ---: | ---: | ---: |
| 球門前 A | 0.105 → 0.016 m | 0.134 → 0.083 m | 86.15% → 82.83% |
| 球門前 B | 0.098 → 0.012 m | 0.116 → 0.027 m | 40.72% → 38.50% |

表內新舊值均用代理標點。B 的新版第 5 格第一次抄錄為 y=36，複查圖上的刻度後更正為 26.8，原紀錄保留在本機 `diagnosis-v2/*before-coordinate-check.json`。手動估計有主觀性，兩張樣本不足以證明改善可以泛化。兩張的保護區、目標遮罩外及總編輯區外變更皆為 0 px。首次 API 350.56 秒，暖機 18.69 秒。沒有將兩張判為使用者採用。

啟動[新版成圖核對頁](http://127.0.0.1:8783)使用以下指令。這次生成的歷史圖可離線載入，僅新增重繪需啟動 [ComfyUI](TACTICS_WHAT_IF.md)。使用者決定存放在獨立目錄，與原本的 8765、8770 分開。

```powershell
& $cvPy defense_review.py --case what_if_shot_case.json --repair-run output-videos/whatif-defense-step3-guided --blade-v2 --archive-spec blade_archive_cases.json --human-review-dir output-videos/defense-review-blade-v2 --port 8783
```

從頂部選擇 A 或 B，按「載入既有成圖」。依[人工驗收說明](TACTICS_HUMAN_REVIEW.md)核對接地、姿態及原位修補。標點後右側影像仍按指定站位畫定位環，量測區另列成圖標點重算及 ±2 px 的取樣範圍。重新載入不採用、近門檻或中央判斷不穩的影像時，先顯示預覽，仍可切回姿態重繪。舊服務須重新啟動才會套用新的介面程式。

### 重做定位實驗

以下指令需要 5.4 的本機歷史輸入與輸出。使用新資料夾。只有 `generate` 會提交實際生成。另用自訂路徑時，複製 [blade_archive_cases.json](blade_archive_cases.json) 並更新兩個 report 路徑。

```powershell
$run = "$base/repeat-01"
& $cvPy diagnose_skates.py prepare $run
# 依 pass-1.png 和 pass-2.png 刻度，按編號把 [x,y] 填入 points.json。看不清就保留 null。
& $cvPy diagnose_skates.py score $run
& $cvPy diagnose_skates.py compare $run
& $cvPy diagnose_skates.py generate $run
```

`score` 會輸出來源偏移、預覽偏移、重繪相對預覽的變化及重複標點差。兩次相差超過 4 px 時先標成不一致。可用 `prepare <另一新目錄> --v2-spec blade_archive_cases.json --seed 62` 檢查新版圖片。此流程不呼叫正式人工儲存 API。

## 工程驗證

```powershell
& $cvPy -m unittest test_tactics test_what_if test_shot_lane test_review_redraw test_human_review test_clip_review
& $cvPy verify_review_archive.py verify --output "$base/integrity-final.json"
& $cvPy verify_clip_artifacts.py "$base/release-clip" "$base/snapshot" "$base/edvinsson" "$base/ferris"
```

- 33 項單元測試通過。舊圖以隔離環境測試退回預覽、快速連續標點、舊分頁衝突及重載。18 組圖片／報告與四支 90 幀影片通過。
- 新幾何頁以獨立 Chrome 測試選幀、拖曳、雙方案、重載、時間輸入及缺資料情境。五組 JSON 重算相符、PNG 解碼尺寸正確、MP4 各解碼 90 幀並與所選落點重畫的檔案一致。
- 20 次幾何拖曳的瀏覽器測試 p95 約 133 ms，包含測試輪詢和重繪等待。第 592 幀背景已就緒的 OpenCV 預覽有 21 筆畫面計時，按最近秩法 p95 約 147 ms。這兩項都不含模型生成時間。
- 若要重跑 [verify_clip.mjs](verify_clip.mjs)，先開獨立測試 Chrome 的 CDP 9234，三份分析依上表順序以 8780、8781、8782 啟動。執行 `node verify_clip.mjs <新下載目錄>`，再把上方驗證指令的 `release-clip` 替換成該目錄。測試使用這次分析的特定 ID，模型或追蹤結果不同時需重新核對。
- `preparation_s` 只記錄載入後到按下匯出的經過時間。自動測試的時長沒有包含先前的人工標註工作。尚未量測教練實際準備時間，也未做真人可用性驗證。

所有試驗檔位於本機 `output-videos/defense-55-57/`。影片、模型、生成圖片、瀏覽器下載及審核紀錄不隨原始碼上傳。
