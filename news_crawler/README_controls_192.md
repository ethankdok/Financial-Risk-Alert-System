# FinTrust｜192 家對照公司歷史新聞蒐集

本模組是「八家問題公司 vs. 192 家暫定 Y=0 對照公司」的**事前新聞 X 特徵資料蒐集管線**。它不負責決定公司是否真的沒有財報不實，也不把未蒐集到的新聞自動設成情緒 0 分。

## 原始母體與時間規則

- 上傳母體：`cohort_list.csv`，原 569 家。
- 排除產業代碼 22、28 的 Y=0；八家 Y=1 全保留。
- `control_manifest_192.csv`：192 家 provisional_zero 對照公司與各自的 `prediction_cutoff`。
- `control_fullnames_192.csv`：對照 `cohort_list.csv` 的公司正式名稱，已核對 192 筆完全一致。
- 搜尋窗口：每家公司 `prediction_cutoff` 當日及之前 730 天；不是事件發生後的新聞。
- 目前尚未人工核實八家 Y=1 的**首次公開暴露日期**，正式模型應再以該日期進行資料截斷。
- 192 家的 `provisional_zero` 仍須核查對照期間是否涉及重大更正、追溯重編或不實事件。

## 程式與輸出

1. `discover_moneydj_historical.py`：MoneyDJ 搜尋頁 → 歷史候選原文網址，保存出版日期、索引頁及每家公司搜尋狀態。預設每家查前 2 頁，所以不能宣稱涵蓋所有歷史新聞。
2. `prepare_192_crawl_queue.py`：核對各公司截止日期，去重、按季挑選有日期證據的候選文章；輸出 `control_coverage_192.csv` 及 `control_crawl_manifest.csv`。`--max-each` 為每家公司搜尋樣本上限，未入選不代表沒有新聞。
3. `crawl_news.py`：實際 HTML/PDF 文字擷取，respect robots、限制速度，標註失效/受限/過短。
4. `audit_news_text.py`：比對文章標題、公司名稱、網站導覽雜訊、財經詞典分數飽和。
5. `extract_news_features.py`：從成功擷取文字計算逐篇與逐季 8 項初步代理特徵。

## Windows 手動執行（先測試少量公司）

```bat
python -m pip install -r news_crawler/requirements.txt
python news_crawler/discover_moneydj_historical.py --manifest news_crawler/control_manifest_192.csv --names news_crawler/control_fullnames_192.csv --codes 1802,1810,1817,2002 --max-pages 2 --out news_crawler/moneydj_pilot
python news_crawler/prepare_192_crawl_queue.py --cohort news_crawler/control_manifest_192.csv --candidates news_crawler/moneydj_pilot/moneydj_candidates.csv --audit news_crawler/moneydj_pilot/moneydj_search_audit.csv --max-each 6 --out news_crawler/control_queue
python news_crawler/crawl_news.py --input news_crawler/control_queue/control_crawl_manifest.csv --out news_crawler/control_results --delay 3
python news_crawler/extract_news_features.py --crawl news_crawler/control_results/crawl_results.csv --articles news_crawler/control_results --out news_crawler/control_features
python news_crawler/audit_news_text.py --crawl news_crawler/control_results/crawl_results.csv --articles news_crawler/control_results --out news_crawler/control_features/news_quality_audit.csv
```

## 學術研究限制

- 歷史來源的日期**必須**在預測截點之前；若原始網站的日期與索引不符需排除並人工確認。
- 網站的「搜尋索引頁」不是新聞全文；只接受原始文章 URL 作為可爬取候選。
- 勿繞過登入、付費牆、驗證碼或網站 robots.txt；資料只用於授權的學術研究，著作權原文勿公開上傳。
- 用到 `TEXT_EXTRACTED_UNVERIFIED` 的文章還須人工抽查全文；MoneyDJ 導覽欄與推薦新聞可能造成情緒錯判。
- `negative_news_ratio` 等欄位是初版中文關鍵詞規則分數，尚非已驗證的情緒模型；`official_negative_ratio` 無官方來源時保持 NA，勿填 0。
- 沒有新聞、來源無法查詢與官方確認失敗是不同情況，三者都不能被直接視作無風險。
- 先完成兩類可比新聞資料後，才以公司為單位做分組驗證；切勿用新聞有無預測 Y，或以同一公司新聞同時進入訓練與測試。
