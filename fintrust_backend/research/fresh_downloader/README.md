# 2026-12-09 修正（接續開發）
- XBRL 下載端點改為 v3 fetcher.py 現場驗證過的 `mopsov.twse.com.tw/server-java/FileDownLoad`（整季 `functionName=show_file2&filePath=/ifrs/YYYY/`；單檔 `functionName=t164sb01&report_id=C`）。原稿的 `/home/html/nas/ifrs/` 與 `t164sb01?step=3` 未經驗證。
- 加入舊版 TLS 相容連線（憑證驗證保持開啟），重試時與標準連線交替；MOPS 在新版 OpenSSL 會 SSLV3_ALERT_HANDSHAKE_FAILURE。
- 修正前視偏誤：預測季前一季（如目標 2021Q4 的 2021Q3）要到截止日後才申報，不再下載／使用；最新可用為前兩季。
- ZIP 內檔名比對放寬為 `tifrs-fr\d+-m\d+-<產業碼>-cr-`。
- 清洗、特徵工程、集群與評估見 `fintrust_backend/scripts/temporal_mining.py`（`python -m scripts.temporal_mining --fresh <輸出資料夾> --financials <features.csv> --out data/mining`）。

# FinTrust 新資料集下載器（2026-12-08）

目標：八個已知案例首次涉案季以前 24 個月，同期同產業完整母體，重新從官方來源取資料。不是舊模型訓練集；不含任何舊模型特徵或預測分數。

## Windows PowerShell
解壓縮後在該資料夾開啟 PowerShell，執行：

```powershell
python -m pip install -r requirements.txt
python download_fresh.py --cases-only --stage mops --max-jobs 3
python download_fresh.py --cases-only --stage xbrl --max-jobs 1
```

上面兩行是實際來源的限量測試，不是完整研究。正式母體需要歷史上市櫃名錄 CSV，欄位見 historical_roster_template.csv；每個日期須是完整上市及上櫃名錄、且日期不晚於案例截止日。不能以現今仍存續公司直接宣稱歷史全母體。名錄包含當時未上市櫃的案例時，需先確認研究市場範圍，不能硬猜。

```powershell
python download_fresh.py --historical-roster historical_roster.csv --stage plan
python download_fresh.py --historical-roster historical_roster.csv --stage mops
python download_fresh.py --historical-roster historical_roster.csv --stage xbrl --single-fallback
```

若目前沒有歷史名錄，可以先用當前官方上市櫃名錄建立**代理母體**、開始擷取，之後補正式歷史名錄：

```powershell
python download_fresh.py --current-roster-proxy --stage plan
python download_fresh.py --current-roster-proxy --stage all --single-fallback
```

此模式自動讀取 TWSE/TPEx 公司名錄，依目前官方產業代碼納入同產業公司。已下市或轉產業案例可能找不到，會列在 plan.json 的 unresolved，仍會下載該案例但不猜測其對照產業。先執行 plan 確認公司清單。再次執行同一命令可以沿用已保存的檔案；未完整解析的重大訊息仍需重查。HTTP 403/429、限制頁出現時停止該階段，不繞過限制。不得用未核實的缺資料填 0。

## 外部新聞（選配）
MOPS 是官方公告，不是獨立新聞。鉅亨及中央社歷史全文需授權，不能虛構免費 API。GDELT 歷史 GKG 提供文章 URL、來源、組織、主題及 tone，不提供完整標題／全文，且涵蓋率不等於全量新聞。使用審核過的公司別名表 news_aliases_template.csv，先做 BigQuery dry run，明確設定費用上限；需要 Google Cloud 專案及本機 Application Default Credentials。

```powershell
python -m pip install google-cloud-bigquery
python download_news.py --project YOUR_PROJECT --aliases news_aliases.csv --max-gib 5
# 確認預估掃描量與費用後，再自行加入 --execute
```

授權新聞資料另依 provider、ticker、published_at、title、body、source_url、source_record_id、rights_basis 匯入；正負例必須使用相同來源、相同日期範圍、相同規則，不挑選可疑新聞。新聞正文需有合法授權。GDELT 組織名匹配是候選，不代表新聞確實與公司有關；必須複核。

## 產物
- cohort.csv：公司×預測季度、來源、暫定 Y（8 家指定案例為 1，其他公司為 provisional_zero；不是官方查證完成）。
- current_directory.csv：若使用當前名錄模式才有。
- raw/：原始官方名錄、MOPS HTML、財報 ZIP／iXBRL，SHA256 命名。
- events/：逐公司年度的公告標題、發言時間、原始列、來源；年度查詢可能分頁或截斷，parsed_unreconciled 不是完整率驗收。
- filings/：每公司季度的 iXBRL 檔案索引。整市場 ZIP 優先；單檔 fallback 只嘗試一般業合併報表。全部版本一律 unverified，filed_at 為空；文件命名不能證明首次申報或企業身份，需另核實原始版本與申報日。2018Q3 前 iXBRL 不在下載範圍，尤其 3191 的觀察窗有缺口，需以官方原始 PDF/XBRL 補足，不可用新版替代。預設暖身 12 季供 TTM、同期特徵工程。 
- progress.sqlite3、download_status.csv：可重跑與失敗紀錄。
- gdelt_news_candidates.jsonl：選配，GDELT 首次觀測時間（不是確定出版時間）。

## 交接給 Claude／組員
1. 先驗收真實下載量、各公司×月份公告覆蓋率，補分頁與完整公告內容、歷史公司名錄、第一版申報日期及版本證據；使用現有 FinTrust CASES 的原始解析器（不是其舊訓練集）計算新取得財報的 Beneish、Dechow、M/F-score 與財務比率。不要用目標季度或截止日後公開資料。
2. 對新語料計算原訂八項文字特徵（negative_news_ratio, sentiment_mean, sentiment_change, uncertainty_tone, litigious_tone, sentiment_volatility, official_negative_ratio, risk_event_count）、事件類型與30/90/180/365天窗口；TF-IDF、SVD、集群、特徵選擇僅在訓練折內 fit。完整母體資料取得後再比較演算法，SMOTE 只用於訓練折。不得將同一案件跨季分散至訓練和測試。
3. 驗證發布時間與預測目標、對照母體、標籤及缺失後，匯出模型資料，報告 Accuracy、Precision、Recall、F1、ROC-AUC、PR-AUC。固定 holdout 原則不變。

## 驗證範圍
本交付是本機下載器，不是已完成的資料集或已訓練模型。已執行 Python 語法檢查、案例計畫及合成解析測試；本執行環境未實際下載所有官方 ZIP，也未執行 BigQuery。官方頁面、檔案命名、限流及權限可能影響下載。若年度公告失敗或 partial，不以空資料代替，需後續修復。 
