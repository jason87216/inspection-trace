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

> 查詢指定批號與截止時間的異常總覽，列出目標批和分批祖先的 SPC 訊號、規格違反及本批 Q-time 超時。用 query_records 查 out_of_spec=true，依來源批號及截止逐頁查完。總覽訊號若截斷，用相同基準、起迄及來源批號查 spc_status。回傳一個 JSON 物件，包含 coverage 和 anomalies 陣列。每個量測訊號列 lot_no、item_code、machine_code、signal、record_id、measured_at、value。每個超時列 signal=QTIME_OVER、lot_no、from_station_code、to_station_code、from_lot_no、to_lot_no、from_end、to_start、hours、limit_hours。每條規則各列一筆。coverage 使用 complete、partial、missing_measurements。可在最外層另附 analysis。

將回答 JSON 存成 out/answer.json。由客戶端匯出**這一案**從第一個到最後一個工具嘗試為 out/calls.json 陣列。每次包含 tool、is_error，成功時 result 放完整 MCP structured_content；逾時及拒絕也要列入。若客戶端只保留文字摘要，該次無法驗證取證與呼叫數。保留原始客戶端紀錄；轉成這三個欄位時維持原順序與內容。執行：

```powershell
uv run --no-sync python -m scripts.evaluate_mcp score out/expected.json out/answer.json out/calls.json
```

## 比對與計分

- 量測以「紀錄 ID、訊號類型」識別，Q-time 以「目標批、起站、迄站」識別。量測的機台、項目、來源批號也必須正確，Q-time 比對兩端來源批號。取證須在實際工具紀錄出現，並符合獨立保存的預期清單。重複同一筆只算一次；同一單位的多個版本有欄位衝突時，該欄位視為錯誤。
- 精確率為成功比對的單位數除以回報單位數；召回率為同一分子除以預期單位數。分母為零回傳 null。附上漏報與錯報的明細。
- 資料準確度逐欄計算。每個回報單位取預期與回報欄位聯集，錯引或不存在的單位各欄均不得分，漏報由召回率反映。時間統一至 UTC；數值按回傳精度比對。coverage 另佔一欄，須有該批、該截止的總覽呼叫。自由分析放在最外層，評分器只讀 coverage 和 anomalies。
- 每個工具嘗試計一次，失敗次數另計。例如預期兩個 SPC 單位，模型正確報一個、重複這一個、另報一個不存在的 ID，則精確率與召回率均為 1/2。若正確單位七欄皆對且 coverage 正確，資料準確度為 8/15。若只抄錯數值，已正確取得且識別的訊號仍可計入召回，數值欄失分。
