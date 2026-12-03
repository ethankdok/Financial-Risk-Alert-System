# FinTrust | 新聞投資誘導與可疑訊號分類器

## 與既有 JSD / Cosine 的差異
- 原有 text_intelligence.py 的 TF-IDF / Naive Bayes 實驗是辨識官方文件的財務相關性；JSD、Cosine 比較跨期文字差異。
- 新增 news_intelligence.py 才是投資新聞語句分類，辨識「投資誘導」及「傳聞／來源風險」。買入、賣出導向目前由明確詞句規則判斷。
- 文字風險與新聞真假是兩個問題。實際公司營收、毛利率等敘述仍由 /api/financial/claims/verify 與官方資料核對。

## 已可執行
- POST /api/news/intelligence，body: {"text":"..."}
- 中文 2–4 字元 TF-IDF、兩個 class_weight=balanced 的 Logistic Regression、命中詞彙的可追溯證據與風險層級。
- Flask 與原有 scikit-learn 依賴即可執行；不連外部大型語言模型，不把使用者輸入當作訓練資料。
- 新聞查證頁使用 ft-news-ml.js 顯示分類卡片，分析方法與訓練狀態收到可展開區。

## 訓練資料及評估
初版使用內建的手工撰寫「示例語料」，只確保功能確實可跑。不是經官方查證的新聞正負例，也沒有可以宣稱的正式偵測準確率。回應 metadata 的 training_source 為 illustrative_bootstrap，validation_status 為 not_externally_validated。

可用台灣 Cofacts 公開查核資料等建立人工標記資料；Cofacts 來源採 CC BY-SA 4.0，使用前請檢查授權、作者與原始新聞來源。不要將「被查核過的訊息」自動視為假新聞；也不要用模型規則產生訓練標籤，避免循環評估。

人工標記 CSV 必填：
document_id,text,investment_inducement,unverified_claim_cues,label_source

兩個 label 值皆為 0 或 1，label_source 需為 human_verified。同一事件的轉載、改寫及同篇段落必須歸在相同 document_id，避免訓練與測試洩漏。建議另外記錄 source_url、published_at、annotator_id、官方查核結論、公司與產業。後續獨立的人工作業要處理不一致的標註。

CLI：
    python news_intelligence.py --annotations news_labels.csv --output ./models/news_cues_v1.pkl

此訓練腳本：
1. 至少 200 筆人工標記句子，40 個不同文件來源。
2. 依文件群組劃分固定 random_state=42 的 75% 訓練集與 25% 測試集。
3. 各類別測試集至少八筆正例與八筆負例，輸出 Precision、Recall、F1、資料來源 SHA-256 和模型 artifact SHA-256。
4. 不自動發布，正式環境需再進行金融專屬的盲測、錯誤案例分析及校準。

部署以 FINTRUST_NEWS_MODEL_PATH 指向由管理者管理的可信模型檔；FINTRUST_NEWS_MODEL_SHA256 必須指定該檔案內容雜湊，否則仍使用內建示例模型。反序列化使用 pickle，切勿載入使用者自行上傳、或來源不可信的模型檔。

## 結果定義
投資誘導、傳聞訊號不等於詐騙或假新聞認定；其中參考強度也不是新聞為假的機率。主張查核 API 另行提供官方證據支持、證據矛盾、證據不足三種結論。

## 回歸測試
python -m unittest discover -s tests -p test_news_intelligence.py
GitHub Actions 也會執行實際 Flask API 和瀏覽器串接測試。
