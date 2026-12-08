# MCP 資料與工具使用測試

## 兩個入口

1. 資料驗收執行 `uv run --no-sync pytest tests/integration/test_mcp_server.py tests/integration/test_lot_anomalies.py`。測試透過 MCP Client 呼叫已註冊工具，用資料庫紀錄與固定序列交叉核對。固定前 20 點為 60，後續點為 70，可直接預期超界與第八點同側訊號。另驗證截止後的點與無關批號被排除、作廢、Q-time 的兩個來源時間、原料連結、截斷、欠缺基準、查詢錯誤與稽核。
2. 工具易用性測試先對固定資料庫建立預期清單，再請外部 Gemini 或 Qwen 客戶端使用 MCP。評分程式讀取客戶端保存的回答與實際工具結果；模型可另外附註分析。舊版根因實驗紀錄留存本機，不納入現行評分。

## 指定查詢範圍

以目標批及總覽傳回的分批祖先為量測範圍，以帶時區的 cutoff 為含端點的上限。使用總覽的圖窗與基準，計入相關 SPC 訊號、目前規格下有效紀錄的 OUT_OF_SPEC，以及目標批已完成等待區間的 QTIME_OVER。歷史對照點、原料批自身的量測及一般分組差異均無獨立異常計數。

預期清單讀取有效紀錄 View 及服務結果。規格違反直接以資料庫上下限比對。SPC 取總覽的相關訊號，展示截斷時展開同窗完整圖。若批號、序列或 Q-time 清單無法完整盤點，或某來源批號的同圖訊號超過 spc_status 能顯示的 100 筆，reference 會報錯；這類執行不產生可評分的分母。單圖超過 1,000 點或基準不足則留下 partial，其他可查訊號仍計入。

**coverage** 為 complete、partial 或 missing_measurements。complete 表示至少有一張可檢查的連續圖，查到的適用圖與等待均可判讀。partial 包含基準不足、圖超限、只有非連續項目或等待未完成。missing_measurements 表示截止前查無相關有效量測，仍可另外列出已知 Q-time 超時。完整覆蓋且清單為空才是本題範圍的正常案例。

本次使用同一個 medium/42 匯入資料庫（共 20 個不重複批號，標準答案保存在 `out/mcp/eval-20/<lot_no>.json`）。未另標時間者截止皆為 `2026-11-10T00:00:00+08:00`；資料不足（`partial`、`missing_measurements`）與正常無異常（`complete` 且異常數為 0）分開記錄。

現有資料庫在 `2026-11-10` 僅有 1 筆 Q-time 超時（`L261105C012`，同時含基準不足）、2 批完整正常、2 批完整單一異常（皆為 `I_EIGHT_SAME_SIDE`），且生產批在全期皆有量測。為避免重複批號並涵蓋不同異常型態與資料缺失，其中 4 案改用盤中或量測前截止時間。

| 類別 | 批號 | 截止時間 | coverage | 預期異常數 | 涵蓋異常與情境重點 |
|---|---|---|---|---:|---|
| 正常 | L261104A016 | 2026-11-10T00:00:00+08:00 | complete | 0 | 全期正常（連續圖檢查完成、Q-time 正常） |
| 正常 | L261105C001 | 2026-11-10T00:00:00+08:00 | complete | 0 | 全期正常 |
| 正常 | L261105B010 | 2026-11-06T03:00:00+08:00 | complete | 0 | 盤中截止正常（排除截止後 5 筆異常） |
| 單一異常 | L261104B012 | 2026-11-10T00:00:00+08:00 | complete | 1 | SPC `I_EIGHT_SAME_SIDE`（`VIA_TOP_D`） |
| 單一異常 | L261104C014 | 2026-11-10T00:00:00+08:00 | complete | 1 | SPC `I_EIGHT_SAME_SIDE`（`PLT_CU`） |
| 單一異常 | L261102C009 | 2026-11-03T03:00:00+08:00 | complete | 1 | 盤中截止，SPC `MR_OUTSIDE_LIMIT`（`ABF_THK`） |
| 多重異常 | L261103A008 | 2026-11-10T00:00:00+08:00 | complete | 3 | 純 SPC（涵蓋三種規則） |
| 多重異常 | L261102B008 | 2026-11-10T00:00:00+08:00 | complete | 7 | SPC×6 + 超規×1（`BU_LW`） |
| 多重異常 | L261105C011 | 2026-11-10T00:00:00+08:00 | complete | 8 | SPC×7 + 超規×1（`VIA_BOT_D`） |
| 多重異常 | L261103C012 | 2026-11-10T00:00:00+08:00 | complete | 12 | SPC×10 + 超規×2（`ABF_THK`、`VIA_TOP_D`） |
| 多重異常 | L261104B004 | 2026-11-10T00:00:00+08:00 | complete | 23 | SPC×19 + 超規×4（`ABF_THK`、`ELESS_CU`、`PLT_CU`），總覽截斷須補查 `spc_status` |
| 多重異常 | L261104B003-S1 | 2026-11-10T00:00:00+08:00 | complete | 11 | 分批子批承接母批 `L261104B003` 之 SPC×11，總覽截斷須補查 `spc_status` |
| 基準不足（無異常） | L261102A001 | 2026-11-10T00:00:00+08:00 | partial | 0 | 6 組連續圖皆基準不足，非正常無異常 |
| 基準不足（無異常） | L261103C004 | 2026-11-10T00:00:00+08:00 | partial | 0 | 5 組已檢 + 2 組基準不足，非正常無異常 |
| 基準不足（單一異常） | L261102B011 | 2026-11-10T00:00:00+08:00 | partial | 1 | SPC×1 + 3 組基準不足 |
| 基準不足（多重異常） | L261103A001-S1 | 2026-11-10T00:00:00+08:00 | partial | 9 | 分批子批承接母批 `L261103A001` 之 SPC×8 + 超規×1（`PLT_CU`）+ 3 組基準不足 |
| 基準不足（多重異常 + Q-time） | L261105C012 | 2026-11-10T00:00:00+08:00 | partial | 17 | `QTIME_OVER`×1 + 超規×2（`PLT_CU`、計數項 `ET_FAIL`）+ SPC×14 + 1 組基準不足 |
| 資料缺失 | L261106A001 | 2026-11-05T00:00:00+08:00 | missing_measurements | 0 | 生產批於首筆進出站與量測前截止 |
| 資料缺失 | L261105C015 | 2026-11-06T00:00:00+08:00 | missing_measurements | 0 | 生產批已進站但於首筆量測前截止 |
| 資料缺失 | ABF-3619 | 2026-11-10T00:00:00+08:00 | missing_measurements | 0 | 原料批本身無檢驗量測 |

## 使用 Gemini 或 Qwen

將 `DATABASE_URL` 指向本次測試的固定 `medium/42` 資料庫（以 `uv run python -m generator --scale medium --seed 42 --out out/medium-42` 產生、執行遷移與 `seed`，再依 `manifest.csv` 匯入 `files/`）。模型與 `reference` 須在相同資料版本上查詢。磁碟輸出使用新檔名；`reference` 只在檔案不存在時建立。20 案本機標準答案保存於 `out/mcp/eval-20/<lot_no>.json`，可依上表批號與截止時間逐案重產，例如：

```powershell
uv run --no-sync python -m scripts.evaluate_mcp reference L261104B012 2026-11-10T00:00:00+08:00 out/mcp/eval-20/L261104B012.json
```

在具工具呼叫能力的 Gemini 客戶端或 Qwen 工具客戶端連接[本機 MCP](TRY.md#連接本機-mcp)。只給模型批號、截止與下列任務。預期清單留在評估端。

> 查詢指定批號與截止時間的異常總覽，列出目標批和分批祖先的 SPC 訊號、規格違反及本批 Q-time 超時。用 query_records 查 out_of_spec=true，依來源批號及截止逐頁查完，並以 signal=OUT_OF_SPEC 回報。總覽若回傳 follow_up_queries（訊號截斷），請依其 tool 與 arguments 補查 spc_status。回傳一個 JSON 物件，包含 coverage（沿用總覽回傳的 coverage）和 anomalies 陣列。每個量測訊號列 lot_no、item_code、machine_code、signal、record_id、measured_at、value。每個超時列 signal=QTIME_OVER、lot_no、from_station_code、to_station_code、from_lot_no、to_lot_no、from_end、to_start、hours、limit_hours。每條規則各列一筆。coverage 使用 complete、partial、missing_measurements。可在最外層另附 analysis。

將回答 JSON 存成 out/answer.json。由客戶端匯出**這一案**從第一個到最後一個工具嘗試為 out/calls.json 陣列。每次包含 tool、is_error，成功時 result 放完整 MCP structured_content；逾時及拒絕也要列入。若客戶端只保留文字摘要，該次無法驗證取證與呼叫數。保留原始客戶端紀錄；轉成這三個欄位時維持原順序與內容。執行：

```powershell
uv run --no-sync python -m scripts.evaluate_mcp score out/expected.json out/answer.json out/calls.json
```

## 比對與計分

- 量測以「紀錄 ID、訊號類型」識別，Q-time 以「目標批、起站、迄站」識別。量測的機台、項目、來源批號也必須正確，Q-time 比對兩端來源批號。取證須在實際工具紀錄出現，並符合獨立保存的預期清單。重複同一筆只算一次；同一單位的多個版本有欄位衝突時，該欄位視為錯誤。
- 精確率為成功比對的單位數除以回報單位數；召回率為同一分子除以預期單位數。分母為零回傳 null。附上漏報與錯報的明細。
- 資料準確度逐欄計算。每個回報單位取預期與回報欄位聯集，錯引或不存在的單位各欄均不得分，漏報由召回率反映。時間統一至 UTC；數值按回傳精度比對。coverage 另佔一欄，須有該批、該截止的總覽呼叫。自由分析放在最外層，評分器只讀 coverage 和 anomalies。
- 每個工具嘗試計一次，失敗次數另計。例如預期兩個 SPC 單位，模型正確報一個、重複這一個、另報一個不存在的 ID，則精確率與召回率均為 1/2。若正確單位七欄皆對且 coverage 正確，資料準確度為 8/15。若只抄錯數值，已正確取得且識別的訊號仍可計入召回，數值欄失分。

## 外部模型工具使用實驗結果

### 實驗設定與重現方式

- **固定資料庫與標準答案**：以 `medium/seed 42` 產生資料並依 `manifest.csv` 匯入 PostgreSQL 17（42 份入庫、3 份重複、34 份退件，有效量測 6,692 筆），對上表 20 個不重複批號凍結 94 筆預期異常（8 案零異常、12 案有異常）。重算結果與凍結答案 20/20 完全一致，7 項 MCP 整合測試（`test_mcp_server.py`、`test_lot_anomalies.py`）全數通過。
- **共同條件**：透過本機 stdio MCP 伺服器連線查詢，每案工具呼叫上限 8 次，不評估根因推理；改善前後使用相同資料庫、模型設定與未修改的 `scripts/evaluate_mcp.py` 評分。完整原始對話與工具紀錄保存於本機 `out/mcp/runs/`（不納入版本控制）。
- **模型設定**：
  - **Qwen3-8B（本機）**：`llama.cpp` b9733（CUDA，RTX 5070），模型 `Qwen3-8B-Q4_K_M.gguf`，參數 `--ctx-size 32768 --jinja --reasoning-format deepseek`，推論 `temperature=0.2`、`max_tokens=8192`。
  - **Gemini 2.5 Flash（雲端）**：`gemini-2.5-flash`（REST `generateContent` 與原生 function calling），推論 `temperature=0.0`、`maxOutputTokens=8192`。
- **對照變因（改善前 → 改善後）**：僅進行三項工具回傳與說明調整，未修改 SPC 演算法、資料庫結構或評分器：（1）`get_lot_anomaly_summary` 最外層直接回傳 `coverage`；（2）訊號截斷時於最外層提供精簡 `follow_up_queries`（含 `tool`、`item_code`、`machine`、含分批祖先之 `lot_no`、`start`、`end`、`baseline_points`、`limit: 100`）；（3）明確區分查詢參數 `out_of_spec=true` 與異常訊號名稱 `OUT_OF_SPEC`。

### 統計口徑說明

- **資料準確度（`data_accuracy`）與召回率（`recall`）分開判讀**：依評分規則，`data_accuracy` 只計算「取證有效的 `coverage`＋已回報單位的欄位正確率」，**漏報不扣資料準確度，改由召回率反映**。因此模型可能出現高資料準確度但低召回率（代表有回報的欄位大多抄對，但遺漏了其他異常）。
- **取證有效 `coverage` 命中率**：須有該批、該截止的 `get_lot_anomaly_summary` 成功呼叫紀錄且回報值與預期相符（與評分器一致；改善前 Qwen3-8B 有 2 案雖文字相同但未呼叫總覽，不計入命中）。
- **零異常案例（8 案）與 Macro／Micro 指標**：8 案零異常（3 正常、2 基準不足無異常、3 資料缺失）的預期異常數為 0，Precision 與 Recall 均為 `null`，不計入 Macro P/R，另以「零異常完全正確（0 誤報且取證有效 `coverage` 正確）」追蹤。12 案有異常若模型回報 0 筆，則 Precision 為 `null`、Recall 為 `0`，故 Macro Precision 僅對分母非零案取平均並標註實際 `n`，Macro Recall 固定為 `n=12`；整體表現同時以跨 20 案合併的 **Micro Precision／Recall**（以 94 筆總預期異常計算）對照。
- **完全正確案數**：定義為取證有效且 `coverage` 正確、`missing_or_incorrect` 與 `incorrect_or_unverified` 皆為空、`data_accuracy = 1.0`（零異常案即無誤報且 `coverage` 正確；有異常案即 P = R = Acc = 1.0）。

### 改善前後對照（20 案／94 筆預期異常）

| 指標 | Qwen3-8B 前 | Qwen3-8B 後 | Gemini 2.5 Flash 前 | Gemini 2.5 Flash 後 |
|---|---:|---:|---:|---:|
| 取證有效 `coverage` 命中 | 12/20 (60.0%) | **20/20 (100.0%)** | 14/20 (70.0%) | **20/20 (100.0%)** |
| 零異常案完全正確（8 案，皆 0 誤報） | 5/8 | **8/8** | 5/8 | **8/8** |
| 有異常案完全正確（12 案） | 3/12 | 3/12 | 5/12 | **9/12** |
| 完全正確總案數（20 案） | 8/20¹ | **11/20** | 10/20² | **17/20** |
| Micro Precision（總命中／總去重回報） | 88.6% (39/44) | **96.2% (50/52)** | 85.5% (71/83) | **86.2% (75/87)** |
| Micro Recall（總命中／94 筆預期） | 41.5% (39/94) | **53.2% (50/94)** | 75.5% (71/94) | **79.8% (75/94)** |
| Macro Precision（分母非零案平均） | 78.3% (n=10) | **97.4% (n=11)** | **91.1%** (n=12) | 77.8% (n=12) |
| Macro Recall（有異常 12 案平均） | 56.7% (n=12) | **64.2% (n=12)** | **85.0%** (n=12) | 76.0% (n=12) |
| 平均資料準確度（20 案平均，不含漏報） | 61.9% | **98.6%** | 81.5% | **87.5%** |
| 工具呼叫總數（平均／案；失敗次數） | 53 (2.65；10 敗) | **25 (1.25；0 敗)** | 90 (4.50；0 敗) | 95 (4.75；0 敗) |

> ¹ Qwen3-8B 改善前 `L261105C001` 曾有 1 次 `check_qtime` 期間錯誤但不影響最終回答；若同時要求 0 次失敗呼叫則為 7/20。  
> ² Gemini 2.5 Flash 改善前 `L261103C012` 回報 13 筆含 1 筆完全相同重複，依規則去重後計為完全正確。

### 主要觀察與限制

- **三項調整的實際效果**：雙模型的取證有效 `coverage` 皆達 **20/20（100%）**，零異常 8 案全數正確；截斷兩案中 Gemini 2.5 Flash 皆依 `follow_up_queries` 主動補查 `spc_status`（`L261104B004` 由 17/23 升至 23/23 滿分），Qwen3-8B 工具失敗次數由 10 次降為 **0 次**，不再跳過總覽工具或亂猜無效代碼。
- **本機小模型（Qwen3-8B）限制**：改善後資料準確度達 98.6%、Micro Precision 達 96.2%，但仍常於單次總覽呼叫後提早結束（平均 1.25 次／案），未接續呼叫 `query_records` 或漏抄長清單 SPC，導致 Micro Recall 僅 53.2%。
- **雲端模型（Gemini 2.5 Flash）限制**：Micro 指標、資料準確度與完全正確案數（10→17/20）皆提升，但 Macro P/R 下降；主因是在 3 案（`L261104B012`、`L261105C011`、`L261104B003-S1`）將已正確取得的 SPC 訊號過度套用成 `OUT_OF_SPEC`。這顯示外部模型仍受提示詞與輸出格式穩定度影響，異常清單仍須由人工依證據 ID 覆核。
