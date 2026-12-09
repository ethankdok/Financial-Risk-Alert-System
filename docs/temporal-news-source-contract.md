# 新聞／重大訊息固定資料來源契約

目標（來自 ChatGPT 對話「預測財務風險模型」）：固定來源、可自動更新、可重複執行；訓練用的資料和網站即時查詢必須走同一組來源，
不使用人工搜尋或 Google 新聞結果；老師要求不使用 TEJ，以官方開放資料為主。

| 來源 | 歷史可回溯 | 取得方式 | 後端現況 | 可作訓練特徵 |
|---|---|---|---|---|
| MOPS 重大訊息 | 是（年／月查詢） | `backfill_year / backfill_month`，job API 的 `collect` | 已實作；覆蓋率不穩（PR #6 Actions 僅 1/8 組完整） | 是（標題） |
| TWSE／TPEx OpenAPI | 否（只有當日清單） | `POST /daily`，建議排程每日 | 已實作，只能往後累積 | 否 |
| 中央社 RSS | 否（只有近期標題與前言） | `POST /companies/{t}/cna` | 已實作，需 `TEMPORAL_CNA_NONCOMMERCIAL_OPT_IN=true` | 否 |
| 中央社／鉅亨授權資料 | 是 | `POST /news/import`（`cna_licensed`／`cnyes_licensed`） | 只有匯入介面，尚無授權憑證 | 是（取得授權後） |
| GDELT GKG | 是（2015 起） | BigQuery，`research/fresh_downloader/download_news.py` 產生 JSONL | 只有中繼資料（網址、tone、組織），沒有標題或全文；匯入端點要求 title，不適合直接匯入 | 僅數值特徵（待做） |
| FinLab 重大訊息 | 是 | Python API | 備選，未接 | 視授權 |

## 訓練與線上一致性規則（已寫進程式）

`scripts/temporal_mining` 與 job API 的 `sources` 參數只接受有歷史的來源（預設 `["mops"]`）。TWSE/TPEx 當日清單與中央社免費 RSS
沒有歷史，若放進特徵，訓練期特徵只看得到 MOPS，上線後卻多了其他來源，分布會不一致，所以傳入會直接回 422／ValueError。
Store 裡其他來源仍會保存，報告的 `unused_sources` 與樣本表的 `src_<來源>_events`、`src_<來源>_months_with_data` 可檢查各來源貢獻。

## 還沒做的

1. 排程：Cloud Scheduler（或 GitHub Actions cron）每日呼叫 `POST /daily` 與 CNA，讓日後資料自動累積。
2. 取得鉅亨或中央社授權後，寫入 `/news/import`，並把來源加進 `sources`；正負例必須同來源、同日期範圍、同規則。
3. GDELT 只能做月度數值特徵（文章數、平均 tone），需另設儲存，不能偽造標題。
4. MOPS 覆蓋率修復（分頁、失敗重試）與歷史公司名錄。

## Known source limits found by real runs (2026-12-09)

* **MOPS answers from its current registry.** For 2358 (廷鑫) every year and every market type returns
  "該公司不繼續公開發行"; the downloader records this as `source_not_public_issuer`, never retries it, and the mining step
  excludes the sample with that reason (`excluded_samples` in metrics.json). It is not treated as "no events".
  The other 7 fixed cases return listings. Cases that left public issuance after the incident therefore lack MOPS history,
  and the current-directory roster has the same survivorship bias for controls: report this as a limitation.
* **Names change.** 4950 is now 金耘國際 (formerly 牧東光電), 3191 is now 雲嘉南 (formerly 和進). Name-matching sources
  (GDELT organisation aliases) must use the name in force at the time, not today's name.
* `scripts/validate_curated_vs_mops.py` compares the hand-curated list with collected MOPS rows (+-1 day, title overlap).
  Curated items from news/company sites are case evidence, not training features.
