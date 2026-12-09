# FinTrust｜新聞全文爬蟲（獨立研究模組）

本模組從八家公司 120 筆原始網址擷取**公開可存取**的新聞、重大訊息與 PDF 文字，不會更動原本的 Flask API 或自動訓練模型。

## 取得資料
來源為 [FinTrust 120 篇事件明細](https://docs.google.com/spreadsheets/d/1QGCxgECRoIXz9T_f-QML2TnBadFK3bz9NHboDCRiwZw/edit)，在 Google Sheets 下載 Microsoft Excel (.xlsx)，放到專案根目錄，例如 news_data.xlsx。請勿上傳原始資料到公開儲存庫。

## Windows 操作（Python 3.11+）
從專案根目錄執行：

1. python -m pip install -r news_crawler/requirements.txt
2. python news_crawler/crawl_news.py --input news_data.xlsx --limit 5
3. 確認前五筆的狀態及文字品質
4. python news_crawler/crawl_news.py --input news_data.xlsx --out news_crawler/results_fulltext

如匯出 CSV，需先選擇「120篇事件明細」工作表再另存 CSV。

## 輸出
- crawl_results.csv：每一筆來源的抓取狀態、原始 URL、最終 URL、日期核對旗標、字元數、SHA-256。
- crawl_results.jsonl：方便後續 Python 管線讀取。
- articles/*.txt：成功擷取的正文；資料不應提交至公開 GitHub。

狀態說明：
- TEXT_EXTRACTED_UNVERIFIED：已取得一定長度的文字，**不表示原始日期及完整性已通過查核**。
- INDEX_PAGE_MANUAL_MATCH：只是搜尋列表，不是文章唯一網址。
- ROBOTS_DISALLOWED_OR_UNKNOWN：網站 robots.txt 禁止或權限無法確認，直接跳過。
- TOO_SHORT_REVIEW：抓到的文字太短，可能是公告短訊或擷取失敗。
- ACCESS_RESTRICTED：限制訪問，不試圖繞過。
- date_conflict=REVIEW：網站頁面日期與清單日期不同。

## 八項新聞特徵的後續計算
本爬蟲只做文字擷取。需要先檢查全文、正確公司、發布日期、重複事件和官方或媒體來源，再計算 negative_news_ratio、sentiment_mean、sentiment_change、uncertainty_tone、litigious_tone、sentiment_volatility、official_negative_ratio、risk_event_count。
建立下一季預測時，僅使用**當時已發布**的新聞；Y 需要轉成下一季 Y_next，不能偷看未來。120 筆清單不涵蓋原研究的全部 201 季。

## 運作與限制
- 預設遵守 robots.txt，對同網域請求間隔最少一秒，預設 2.5 秒。
- 不繞過驗證碼、登入、付費牆或網站的存取限制；遵守網站條款及著作權。
- 爬到 PDF 掃描圖片時無 OCR，需人工處理。
- 原始正文應留在本機供研究使用，不宜發佈到公開 repo。
- 不會自動接入 Firebase 或啟動背景排程。

## CSV 必備欄位
公司、公司代碼、發布日期、事件季度、標題、文件摘要、原始新聞網址（可爬蟲）。最後一欄也接受來源網址。
