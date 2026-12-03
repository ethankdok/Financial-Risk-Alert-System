# FinTrust 新聞標籤作業標準 v1.0

## 研究目標與 Y 定義
新聞文字分類與財務真偽查核是兩種不同工作，標籤不得混用。

| 欄位 | 1 | 0 | 不可逕行標註 |
| --- | --- | --- | --- |
| investment_inducement | 訊息本身呼籲入金、買賣、保證報酬、付費帶單、急迫交易等 | 中性新聞、官方資料與反詐宣導，即使引述「保證獲利」 | 諷刺、語境不清或來源截斷 |
| unverified_claim_cues | 把匿名高層、未公開內線、網傳無來源截圖等當成既成事實或投資依據 | 清楚引用官方資料，或明確說明只是未核實消息且未作確定斷言 | 無足夠句子、轉貼網址無內文 |

另一個獨立欄位 factcheck_verdict 保留 true / false / partly_false / insufficient / clarification / not_checked 六類，不用錯誤的 0/1 二元對應。它必須連結到與該主張逐項相符的專業查核報告或官方證據。單純被人轉傳、被檢舉、出現 RUMOR 標籤，都不等於假新聞已經被證實。

Cofacts 是群眾協作來源；它的 RUMOR / NOT_RUMOR / OPINIONATED / NOT_ARTICLE 是網友查核回覆種類，應作為「候選查核線索」，不能直接轉成模型的人工真值。Cofacts 官方 README 亦明示查核回覆可能有錯誤。

官方定義： https://huggingface.co/datasets/Cofacts/line-msg-fact-check-tw/blob/main/README.md
專業查核分級： https://tfc-taiwan.org.tw/fact-checking-indicators-explanation/
授權條款： https://github.com/cofacts/opendata/blob/master/LEGAL.md

## 輸入資料與授權
先在 Hugging Face 登入並同意 Cofacts 資料使用者條款，再下載三張原始 CSV ZIP：articles.csv.zip、article_replies.csv.zip、replies.csv.zip。不能繞過同意或將 HF_TOKEN 放入 GitHub。資料附帶 CC BY-SA 4.0 與 Cofacts 指定來源署名；公開研究／再散布請遵循條款。

## 批次建立候選標籤（不會產生假 Y）
使用以下指令：

    python scripts/build_news_annotation_queue.py cofacts --articles articles.csv.zip --article-replies article_replies.csv.zip --replies replies.csv.zip --output data/news_review_candidates.csv --limit 1200

程式：
1. 從 articles 篩選 NORMAL、TEXT、金融／投資相關訊息。
2. 根據 articleId 對應 article_replies，再以 replyId 對應 replies；排除刪除關聯及類別不符資料。
3. 留存原始文字、來源網址、文章 ID／回覆 ID、時間、查核參考、來源衝突、文字 SHA-256。
4. 對正規化內容去重；以穩定 hash 抽候選池，按 conflicting、rumor_review、nonrumor_review、unreferenced、unclassified 分桶輪流取樣。這是取得多元審查樣本，不是全台新聞盛行率的代表性抽樣。
5. 同時寫入 news_review_candidates_blind.csv，供語言分類審查者盲審，不暴露原本的 Cofacts 查核傾向。
6. 寫入 news_review_candidates.manifest.json，保存原始 ZIP hash、輸出 hash、抽樣規則、各類筆數與 Cofacts 授權。

所有候選資料的 label_source 都是 source_hint_only，兩個二元訓練標籤欄保持空白。

## 依模型不確定度安排優先複核
初步候選篩選還可選擇下列指令建立 Supervisor（非標註者）工作表：

    python scripts/build_news_annotation_queue.py triage --queue data/news_review_candidates.csv --output data/news_uncertainty_triage.csv

系統會列出 TF-IDF/LR 初步模型最不確定的項目、模型與可解釋詞彙規則明顯不一致的項目、以及 Cofacts 回覆本身互相衝突的項目。這些僅用來安排審核優先順序，不產生 Y，也不展示給盲審標註者；因為初版模型使用示例語料，輸出只能作為相對排序的參考，不能解讀為已校準的真假機率。

## 雙審與裁決
用 docs/research/templates/news_dual_reviewer_annotations.csv 建立 reviews.csv，每筆需兩名不同審查者獨立判讀兩個語言二元標籤。不得參照模型輸出抄答案；先看盲審表，事實查核欄再核對外部查核來源。可追加審查筆記與完整來源 URL。

執行：

    python scripts/build_news_annotation_queue.py reconcile --queue data/news_review_candidates.csv --reviews data/reviews.csv --output data/news_train_approved.csv --unresolved data/news_adjudication_queue.csv

每筆只有兩位審查者相同、標籤合法、外部真偽裁定附有效 HTTPS 參考網址，才會提升為 label_source=human_verified，流入批准表。其他資料保留在仲裁清單，不將缺漏當成負例；若有爭議，應由第三人參照證據核對後重審或另留有版號的裁決紀錄，不能由模型決定。

輸出的品質統計包含：總候選數、雙審一致通過數、爭議數、每項語言標籤的雙人一致率與 Cohen's kappa，以及兩位審查者各自的正例比例。樣本少、類別單一時 kappa 不穩定；正式報告必須一同呈現類別分布與錯誤分析。

## 訓練與驗收
將通過品質檢查的批准資料交給已建置的分類模型：

    python news_intelligence.py --annotations data/news_train_approved.csv --output models/news_cues_verified.pkl

現有訓練程式至少要求 200 個通過審核句子、40 個不同 document_id，使用文件群組 75/25 holdout，再計算 Precision／Recall／F1。這只是初始技術門檻，不代表 200 筆足以有高辨識力。正式研究還應：
- 補充從未被通報的中性財經新聞與反詐警語作負例，降低樣本選擇偏差。
- 人工合併同一事件不同文章、轉載或改寫的 document_id，再進行 train/test 分組，防止事件洩漏。
- 加入發布時點的測試；較晚的澄清、查核結果不能被當成當時可得的新聞特徵。
- 在完全相同測試集比較詞典、TF-IDF+Naive Bayes、Logistic Regression、SVM，重點檢查 Precision、Recall、F1、PR-AUC 及類別混淆矩陣。
- 分析正常新聞、反詐教育、失實財務數值、冒用媒體、匿名內線、部分錯誤、沒有充分證據等誤判。
- 留存輸入檔 SHA-256、規範版號、模型版號、固定切分種子及實際執行效能，再發布到正式站。

## 本次完成範圍
已提交可執行的離線候選標記與雙審流程、資料表範本及自動測試。真實 Cofacts ZIP、實際雙人標註結果與正式測試分數尚未匯入，所以不能聲稱已完成某固定筆數的真實正負例或真實效能。
