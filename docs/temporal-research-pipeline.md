# FinTrust 時序研究資料 Pipeline（第一版）

## 資料來源與狀態

- TWSE 上市每日重大訊息：官方 JSON，批次輪詢；以發言日期時間入庫。
- TPEx 上櫃每日重大訊息：官方 JSON，批次輪詢；以發言日期時間入庫。
- MOPS 歷史重大訊息：沿用既有 MOPS 來源傳輸，新增按公司及月份回補、保留原始清單列。這不是公告全文下載器。遇分頁、格式異常、跨月回傳或空白頁，不得宣稱歷史完整。
- 中央社 RSS：固定產經 RSS，只保存可取得的標題、前言及連結；非商業使用需確認條款並明確設定 TEMPORAL_CNA_NONCOMMERCIAL_OPT_IN=true。RSS 不提供完整歷史。
- 鉅亨、中央社授權歷史資料：提供格式化匯入端點，尚未取得授權 API 的憑證與規格，未直接連線。
- GDELT：接收已擷取的 GKG 歷史 metadata，保留 first_seen_at；未建立 BigQuery 歷史擷取程式，不用 DOC API 假裝能抓十年資料。
- XBRL：接收既有擷取器輸出的已驗證首次申報資料；未證實版本的即時下載資料不得輸入此研究庫。原始檔案雜湊及真實申報時間必須由上游歸檔程序核對。此服務驗證欄位契約，不自行證明所傳版本真實。

## API（沿用管理端 X-Ingestion-Token）

前綴 /api/v1/research/temporal：
POST /daily {"tickers":["8084","2358","8927","4132","8935","1806","4950","3191"]}
POST /companies/8084/backfill/2021-09
POST /companies/8084/cna {"aliases":["巨虹電子","巨虹電子股份有限公司"]}
POST /news/import
POST /xbrl/first-filings/import
GET /companies/8084/features?cutoff=2021-09-30T23%3A59%3A59%2B08%3A00&months=24
GET /companies/8084/coverage
GET /companies/8084/events?cutoff=2021-09-30T23%3A59%3A59%2B08%3A00

DATASTORE_BACKEND=firestore 時使用獨立 fintrust_temporal_*_v1 collections；本地 SQLite 使用 TEMPORAL_DATABASE_PATH。原有線上風險模型資料不被覆寫。管理端需配置既有 token；請不要在公開 repo 放 token 或授權新聞原文。

## 清洗及特徵

統一民國及西元日期、台北時區、Unicode、空白；依來源、公司、公開時間、標題、原始內容建立內容雜湊；以公開時間及標題的標準化值做保守跨來源去重，原觀測保留。新聞 alias 匹配僅為候選，短名容易誤判，正式訓練前須審核。事件分類採可重現規則，保留候選主題而非人工風險分數。

每月輸出官方事件、新聞、財報更正、治理、融資、關係人、信用損失、營收、投資、法律、媒體澄清、注意交易、存貨、展望等觀測計數及覆蓋狀態。沒有抓到資料不代表無事件；未驗證完整的計數只是下界。輸入首次財報的 filed_at、period、archive_sha256、source_url、statement_scope、metric、value、unit、currency、mapping_version、version=first_verified、source_kind=mops_xbrl；metric 使用 CASES 既有 extractor 欄位。每個月只可使用已申報的數值，衝突排除並揭露；重用 calculate_stage 計算 Beneish、Dechow、M/F-score 與既有財務特徵，缺漏保留而非以零補值。尚未完成可訓練的 NLP 向量或全套特徵選擇。

## 案例與正常對照

已知案例（使用者提供期間，未在此程式中核實官方標籤）：
8084 2021Q4–2023Q3；2358 2022Q4–2023Q3；8927 2022Q4–2025Q3；
4132 2020Q4；8935 2020Q4–2023Q4；1806 2020Q3–2024Q2；
4950 2021Q3–2023Q2；3191 2019Q2–2019Q4。

初期建議以每家公司首次涉案季度為預測目標，避免把同案跨期當獨立事件。正常候選取同季度、當時同產業、類似規模與上市櫃別的公司；可先採 1:1，再比較 1:3、1:5（不是已確認的使用者指定比例）。正常候選需以官方事件查核及足夠觀察期確定 Y=0 的操作性定義，非「搜尋不到新聞」即正常。歷史公司母體、產業、上市櫃與標籤證據應先整理。樣本 manifest 欄位：ticker、target_quarter、y、label_evidence、industry、industry_as_of、control_reviewed（負例必需）。不提供假負例或憑空填寫的標籤。

在 fintrust_backend 下：
    python -m scripts.temporal_backfill reviewed_manifest.json --months 24 --max-requests 100
    python -m scripts.temporal_backfill reviewed_manifest.json --export-only

採限速、按窗口重跑、資料與覆蓋分開存放，匯出 JSONL。尚未確認 MOPS 分頁、全文、歷史新聞覆蓋及首次財報完整；因此目前輸出明示 training_ready=false。之後以公司/案件隔離、按時間切分、訓練折內進行特徵選擇與不平衡處理，對照樣本需符合歷史時間與可觀測範圍。固定 holdout 原則維持不變。

## 測試

    cd fintrust_backend
    python -m pytest tests/test_temporal_research_pipeline.py -q

測試涵蓋公告時間、日期轉換、歷史月份、去重、缺漏、版本限制與未來資料排除。測試為合成 fixture，不是實際 API 回補驗收。需在有網路的開發環境與既有 CASES runtime 執行，並用實際來源驗證涵蓋率後，才可進入模型訓練及部署。

## 資料集 Job API（收集 → 清洗／特徵 → 集群與評估）

前綴 `/api/v1/research/temporal/dataset`，同樣需要 `X-Ingestion-Token`。一次只允許一個 job（MOPS 需慢速輪詢）。

    POST /jobs   {"samples":[{"ticker":"8084","target_quarter":"2021Q4","y":1,"industry":"29"},
                             {"ticker":"8096","target_quarter":"2021Q4","y":0,"industry":"29"}],
                  "months":24,"collect":true,"max_requests":100,"sleep_seconds":2,
                  "financials":[{"code":"8084","period":"2021Q2","M_Score":"-1.57","F_Score":"0.88"}]}
    GET  /jobs/{id}            # state: queued|collecting|mining|done|failed；done 時含 report
    GET  /jobs/{id}/samples    # 每個公司×預測季度的特徵列

流程：`collect`（沿用 temporal_dataset.collect，年度批次、限速、連續失敗停止）→ `scripts/temporal_mining`
（截止日內 24 個月事件、八項文字特徵、30/90/180/365 天窗口與 12 類事件計數、法定申報期限內的財務特徵、
事件集群、留一產業交叉驗證，標準化／TF-IDF／SVD／KMeans 皆只在訓練折內 fit）。
y=1 只接受固定八案例及其首次涉案季度；其餘需明確標 0，且為暫定對照。監督式分數只有在 ≥3 個產業同時有正例與
對照、且 MOPS 窗口覆蓋完整時才產生，否則 report.supervised 為 blocked。結果為研究報告，training_ready 恆為 false，
不會部署成線上預測模型。Cloud Run 請用 DATASTORE_BACKEND=firestore 並啟用 CPU always allocated（背景執行緒）。

## GDELT tone features (numeric only)

`research/fresh_downloader/download_news.py --execute` writes `gdelt_news_candidates.jsonl` (metadata and GKG `V2Tone`,
no article text). `scripts/gdelt_features.py` turns it into as-of columns `gd_w{30,90,180,365}_{n,domains,neg_share,mean_tone,mean_pos,mean_neg,mean_polarity}`.
Use `python -m scripts.temporal_mining --fresh DIR --gdelt ...`, or `"use_gdelt": true` in the job API with the server env
`FINTRUST_FRESH_ROOT` pointing at the folder (a client never supplies a path). GDELT never changes sample eligibility
(MOPS coverage still decides). Counts are lower bounds: matching uses reviewed English organisation aliases, so small caps may
have no articles, and a window with no articles has count 0 but tone NaN (not observed, not neutral).
