# 預警功能部署步驟（Cloud Run）

專案 `fintrust-alert-ccu`、區域 `asia-east1`、網站服務 `financial-risk-web`、API 服務 `fintrust-api`（與 `deploy/user_first_cloud_run_release.sh` 相同）。
先部署成「不接流量的候選版本」，驗證通過再切換流量，隨時可以退回。以下在 Google Cloud Shell 執行。

## 設計摘要

| 問題 | 作法 |
|---|---|
| 模型檔不在 Git | 放在 Cloud Storage 儲存桶，API 啟動時下載到 `/tmp/model_export`（`scripts/model_sync.py`） |
| 現場算出的結果實例重啟就消失 | 預警資料存 Firestore 集合 `forecast_scores`（`FINTRUST_FORECAST_STORE=firestore`），文件編號 `<代號>_<季度>` |
| 工作狀態只在單一實例記憶體 | API 固定 1 個實例並持續配置 CPU（`--max-instances=1 --min-instances=1 --no-cpu-throttling`） |
| 被大量觸發抓取 | Flask 依訪客位址限制（預設每 10 分鐘 6 次新的現場查詢、每分鐘 300 次預警請求）；API 全站每小時最多 30 次新下載。已算好的結果不扣額度，也不需要登入 |

## 1. 上傳模型檔（只做一次，模型更新時重做）

在你的電腦（PowerShell，`fintrust_backend` 資料夾）：

```powershell
gcloud config set project fintrust-alert-ccu
gcloud storage buckets create gs://fintrust-alert-ccu-model --location=asia-east1 --uniform-bucket-level-access
gcloud storage cp data\model_export\model_headline.joblib data\model_export\model_content.joblib data\model_export\model_card.json data\model_export\risk_scores.json gs://fintrust-alert-ccu-model/model_export/
```

儲存桶名稱已被使用的話換一個，後面的 `FINTRUST_MODEL_BUCKET` 要同步改。

## 2. 把現有預警資料灌進 Firestore（只做一次）

```powershell
gcloud auth application-default login
$env:GOOGLE_CLOUD_PROJECT = "fintrust-alert-ccu"
..\.venv312\Scripts\python.exe -m scripts.seed_forecast_store --file data/model_export/forecast_scores.json --dry-run
..\.venv312\Scripts\python.exe -m scripts.seed_forecast_store --file data/model_export/forecast_scores.json
```

先看 `--dry-run` 列出的文件編號對不對，再正式寫入。

## 3. 給 API 服務的權限（Cloud Shell）

```bash
SA=$(gcloud run services describe fintrust-api --region=asia-east1 --format='value(spec.template.spec.serviceAccountName)')
echo $SA
gcloud storage buckets add-iam-policy-binding gs://fintrust-alert-ccu-model --member="serviceAccount:$SA" --role=roles/storage.objectViewer
gcloud projects add-iam-policy-binding fintrust-alert-ccu --member="serviceAccount:$SA" --role=roles/datastore.user
```

`datastore.user` 如果這個服務帳號已經有（正式站已經在用 Firestore），第二行會顯示已存在，不用處理。

## 4. 建置並部署候選版本（Cloud Shell，沿用既有的正式站發布腳本）

腳本 `deploy/user_first_cloud_run_release.sh` 會用私有檔案建置映像檔、跑離線測試、部署成「不接流量的候選版本」，不會動到正式流量。
新增的 `FINTRUST_API_DEPLOY_FLAGS` 讓你把這次需要的設定（單一實例、記憶體、環境變數）加到 API 候選版本。

```bash
cd ~/Financial-Risk-Alert-System            # 你之前部署用的 clone，路徑依實際為準
git fetch origin && git checkout feature/fintrust-forecast-integration-20261210 && git pull
git status --porcelain                       # 必須沒有任何輸出

export FINTRUST_COFACTS_MODEL_FILE=...       # 你之前部署時用的私有檔案路徑（cofacts_svm.json.gz）
export FINTRUST_CASES_RUNTIME_FILE=...       # fintrust_cases_runtime.zip
export FINTRUST_DUAL_RUNTIME_FILE=...        # fintrust_dual_runtime.zip
export FINTRUST_API_DEPLOY_FLAGS="--max-instances=1 --min-instances=1 --no-cpu-throttling --memory=2Gi --cpu=2 --timeout=300 --update-env-vars=FINTRUST_RISK_EXPORT_DIR=/tmp/model_export,FINTRUST_LIVE_DIR=/tmp/fintrust_live,FINTRUST_FORECAST_STORE=firestore,FINTRUST_MODEL_BUCKET=fintrust-alert-ccu-model"

bash deploy/user_first_cloud_run_release.sh stage
```

- 腳本會先做離線測試（要幾分鐘）。結尾顯示 `STAGED; production unchanged.` 和 `Candidate website: <網址>` 才算成功。
- 顯示 `Existing release state` 代表上一次發布的狀態檔還在（`~/.fintrust-user-first-release-state`，裡面有退回用的資訊），不要刪，先問清楚上一次發布是不是已經完成。
- 腳本的建置範圍已加入 `fintrust_backend/scripts/` 和 `fintrust_backend/research/fresh_downloader/`，API 映像檔需要它們。

## 5. 驗證候選版本

候選網站網址記在狀態檔的第 7 行：

```bash
WEB_CAND=$(sed -n 7p ~/.fintrust-user-first-release-state); echo $WEB_CAND
cd fintrust_backend
python3 -m scripts.verify_forecast_deploy "$WEB_CAND" --stored 2330 --live 3037
```

`--live` 請填一家你**還沒有查過、不在 Firestore 裡**的公司（這裡用 3037），否則會直接讀到已存的結果，測不到現場抓取。每一行都要是 `PASS`：

- `model card`：API 取得了模型檔。
- `stored forecast 2330`：Firestore 的預警資料讀得到。
- `live query 3037 finished`：真的從雲端連到證交所、抓公告、計分並存檔。**這一行失敗並顯示「目前無法取得公告資料」，代表雲端連不上證交所**。這不是程式問題，沒辦法靠改程式解決，此時改用「只顯示預先算好的公司」並關閉現場查詢（見文末）。
- 最後一行確認算完的結果之後讀得到。

再用手機和電腦打開候選網址手動看一遍：搜尋公司、進度視窗、結果頁、會員頁、登入。

Cloud Run 記錄裡如果出現 `forecast rate limit reached for visitor key ...`，確認那個 key 是一般訪客位址。如果全部都是 Google 的位址（例如 `35.` 或 `2600:1901` 開頭），代表前面還多一層代理，把網站服務的環境變數 `FINTRUST_TRUSTED_PROXY_HOPS` 改成 2。

## 6. 切換流量（腳本會自動退回失敗的發布）

手動確認沒問題後：

```bash
cd ~/Financial-Risk-Alert-System
bash deploy/user_first_cloud_run_release.sh promote --browser-verified
```

結尾顯示 `PROMOTED: <正式網址>`，並印出退回指令（前一個版本會保留）。

## 若雲端連不上證交所

預先算好的公司仍然可以查。關閉現場查詢的方法：在 API 服務設定 `FINTRUST_LIVE_JOBS_PER_HOUR=0`，新的現場查詢會回「查詢繁忙」。要新增公司時，在你的電腦用 `scripts.score_quarter --live` 算完，再執行第 2 步把新結果灌入 Firestore。

## 環境變數

| 變數 | 服務 | 說明 |
|---|---|---|
| `FINTRUST_RISK_EXPORT_DIR` | API | 模型檔位置，雲端用 `/tmp/model_export` |
| `FINTRUST_LIVE_DIR` | API | 現場下載的暫存資料夾，`/tmp/fintrust_live` |
| `FINTRUST_FORECAST_STORE` | API | `file`（預設）或 `firestore` |
| `FINTRUST_FORECAST_COLLECTION` | API | Firestore 集合，預設 `forecast_scores` |
| `FINTRUST_MODEL_BUCKET`、`FINTRUST_MODEL_PREFIX` | API | 模型檔的儲存桶與資料夾（預設 `model_export/`） |
| `FINTRUST_LIVE_JOBS_PER_HOUR` | API | 全站每小時新下載上限，預設 30 |
| `FINTRUST_JOB_LIMIT`、`FINTRUST_JOB_WINDOW` | 網站 | 每位訪客新現場查詢次數與秒數，預設 6 次 600 秒 |
| `FINTRUST_FORECAST_REQ_LIMIT` | 網站 | 每位訪客每分鐘預警請求數，預設 300 |
| `FINTRUST_TRUSTED_PROXY_HOPS` | 網站 | 信任的代理層數，預設 1 |
| `FINTRUST_SEMANTIC` | API | `1` 才會算「語意訊號」（各風險概念與公告標題的語意相似度）。`Dockerfile.fastapi` 預設為 1，並在建置時下載 `BAAI/bge-small-zh-v1.5`（約 95 MB），執行時不連 Hugging Face。模型載入失敗時記錄的 `semantic` 為空值，預警分數不受影響。語意訊號只用來說明，不進分數 |

## 尚未解決的事項

- 公開資訊觀測站的使用條款。畫面只顯示公告標題與年度列表連結，不顯示內文。
- 只有一個 API 實例時，API 的其他功能也共用同一個實例。流量變大前要把工作狀態改成存 Firestore。
