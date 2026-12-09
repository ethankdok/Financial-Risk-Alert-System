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

## 4. 建置並部署候選版本（不接流量）

在 repo 根目錄、乾淨的 checkout：

```bash
STAMP=$(date -u +%y%m%d%H%M%S)
API_IMG=$(gcloud run revisions describe $(gcloud run services describe fintrust-api --region=asia-east1 --format='value(status.traffic[0].revisionName)') --region=asia-east1 --format='value(spec.containers[0].image)' | cut -d@ -f1 | cut -d: -f1):forecast-$STAMP
WEB_IMG=$(echo $API_IMG | sed 's#fintrust-api#financial-risk-web#')   # 以實際的映像檔名稱為準，不同請手動填
gcloud builds submit . --config=deploy/cloudbuild-fastapi.yaml --substitutions=_IMAGE=$API_IMG
gcloud builds submit . --config=deploy/cloudbuild-flask.yaml --substitutions=_IMAGE=$WEB_IMG

gcloud run deploy fintrust-api --region=asia-east1 --image=$API_IMG --no-traffic --tag=forecast \
  --max-instances=1 --min-instances=1 --no-cpu-throttling --memory=2Gi --cpu=2 --timeout=300 \
  --update-env-vars=FINTRUST_RISK_EXPORT_DIR=/tmp/model_export,FINTRUST_LIVE_DIR=/tmp/fintrust_live,FINTRUST_FORECAST_STORE=firestore,FINTRUST_MODEL_BUCKET=fintrust-alert-ccu-model

API_TAG_URL=$(gcloud run services describe fintrust-api --region=asia-east1 --format=json | python3 -c 'import sys,json;print([t["url"] for t in json.load(sys.stdin)["status"]["traffic"] if t.get("tag")=="forecast"][0])')
gcloud run deploy financial-risk-web --region=asia-east1 --image=$WEB_IMG --no-traffic --tag=forecast --update-env-vars=FINTRUST_API_BASE_URL=$API_TAG_URL
WEB_TAG_URL=$(gcloud run services describe financial-risk-web --region=asia-east1 --format=json | python3 -c 'import sys,json;print([t["url"] for t in json.load(sys.stdin)["status"]["traffic"] if t.get("tag")=="forecast"][0])')
echo $WEB_TAG_URL
```

映像檔名稱的取得方式依你現有的命名而定，不一致時照 `user_first_cloud_run_release.sh` 的 `image_base` 邏輯手動填。
`deploy/user_first_cloud_run_release.sh` 的 `preflight` 會拒絕「樣板環境變數與目前流量版本不同」的情況，所以這次候選版本請用上面的指令，不要用那支腳本的 `stage`。

## 5. 驗證候選版本（在 repo 的 `fintrust_backend` 資料夾，任何電腦都可以）

```bash
python -m scripts.verify_forecast_deploy "$WEB_TAG_URL" --stored 2330 --live 2327
```

每一行都要是 `PASS`：

- `model card`：API 取得了模型檔。
- `stored forecast 2330`：Firestore 的預警資料讀得到。
- `live query 2327 finished`：真的從雲端連到證交所、抓公告、計分並存檔。**這一行失敗並顯示「目前無法取得公告資料」，代表雲端連不上證交所**。這不是程式問題，沒辦法靠改程式解決，此時改用「只顯示預先算好的公司」並關閉現場查詢（見文末）。
- 最後一行確認算完的結果之後讀得到。

再用手機和電腦打開 `$WEB_TAG_URL` 手動看一遍：搜尋公司、進度視窗、結果頁、會員頁、登入。

Cloud Run 記錄裡如果出現 `forecast rate limit reached for visitor key ...`，確認那個 key 是一般訪客位址。如果全部都是 Google 的位址（例如 `35.` 或 `2600:1901` 開頭），代表前面還多一層代理，把網站服務的環境變數 `FINTRUST_TRUSTED_PROXY_HOPS` 改成 2。

## 6. 切換流量（可退回）

```bash
gcloud run services update-traffic fintrust-api --region=asia-east1 --to-tags=forecast=100
gcloud run services update-traffic financial-risk-web --region=asia-east1 --to-tags=forecast=100
```

退回：把流量切回前一個版本 `gcloud run services update-traffic <服務> --region=asia-east1 --to-revisions=<舊版本>=100`（舊版本名稱用 `gcloud run revisions list` 查）。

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

## 尚未解決的事項

- 公開資訊觀測站的使用條款。畫面只顯示公告標題與年度列表連結，不顯示內文。
- 只有一個 API 實例時，API 的其他功能也共用同一個實例。流量變大前要把工作狀態改成存 Firestore。
