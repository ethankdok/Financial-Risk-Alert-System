# FinTrust｜新聞全文 → 八個新聞情緒／事件 X 特徵

本工具接續 \`crawl_news.py\`，從其輸出的 \`crawl_results.csv\` 和 \`articles/*.txt\` 自動產生：

- \`news_event_features.csv\`：逐篇情緒、語氣、風險事件、資料品質
- \`news_quarter_features.csv\`：逐公司／季度 8 欄 X 及覆蓋率
- 不修改既有 Flask、FinTrust 資料庫、Y 標籤或模型

## 使用（Windows PowerShell／CMD）

在 repo 根目錄：

\`\`\`bat
python -m pip install -r news_crawler/requirements.txt
python news_crawler/crawl_news.py --input news_data.xlsx --out news_crawler/results_fulltext
python news_crawler/extract_news_features.py --crawl news_crawler/results_fulltext/crawl_results.csv --articles news_crawler/results_fulltext --out news_crawler/feature_results
\`\`\`

前五筆測試先在爬蟲命令加上 \`--limit 5\`。**請勿把全文或自動生成的 CSV 上傳到公開 repository**。

若已有一份原 201 季的季度索引 CSV（表頭：\`company_code,quarter\`）：

\`\`\`bat
python news_crawler/extract_news_features.py --crawl news_crawler/results_fulltext/crawl_results.csv --articles news_crawler/results_fulltext --quarters quarters_201.csv --out news_crawler/feature_results
\`\`\`

這只會「對齊」201 個季度：沒有可分析全文的季度，8 欄 X 仍是空白，**不會假造零分或補新聞**。

更嚴格做法是人工查核後提供 \`--review reviewed.csv\`（\`company_code,url,approved\`，approved=1/yes/true），只使用通過人工審核的文章。若不提供，\`TEXT_EXTRACTED_UNVERIFIED\` 可計算**研究代理值**，輸出會標記 \`UNVERIFIED_TEXT_PROXY\`。

## 八個特徵的可重算定義

1. \`negative_news_ratio\`：該季字典得分 <= -1/3 的有效文章比例
2. \`sentiment_mean\`：該季文章情緒代理分數平均，分數截斷至 [-1,1]
3. \`sentiment_change\`：本季平均 − **緊接上一季**平均；前季無全文則留白
4. \`uncertainty_tone\`：不確定性詞命中總數／所有有效全文非空白字元數 × 100
5. \`litigious_tone\`：法律詞命中總數／所有有效全文非空白字元數 × 100
6. \`sentiment_volatility\`：該季文章分數之樣本標準差，少於 2 篇留白
7. \`official_negative_ratio\`：**可從官方網域確認**的負面文章比例；新聞轉載公告仍標為未確認，不冒充官方
8. \`risk_event_count\`：七類財務／治理／法遵事件，以「日期＋事件類型」去重後的提及數

情緒代理分數為 \`clip((2×正面詞命中−2×強負面詞命中−弱負面詞命中)/3, -1, 1)\`。詞庫是**啟發式、未校準的中文初版**，不等於 FinBERT、人工標註或經文獻驗證的企業舞弊特徵。相關新聞可能屬於以前的舊案，仍需人工核對事件背景。

## 防止研究資料洩漏

- 只有 \`TEXT_EXTRACTED_UNVERIFIED\` 且非日期衝突、非重複 URL、文字完整的文章才進行代理特徵計算。
- 日期以原來源索引為準；網頁中存在另一發布日期時會排除並待人工核對。對於未提供日期的網頁，**並不代表日期經過確認**。
- \`--cutoff\` 可以限制新聞最晚發布日。每季預測還應嚴格以「當季截止日之前」截斷文章，不得使用晚於預測時點的資訊。
- 201 季原資料中的 65 個 Y=1 是原始當季標籤，不是 \`Y_next\`。這個工具**不會自動造出下一季或下一年標籤**；需用原始已核定 Y，按照季度重新對齊。
- 八家曾發生財報不實的公司仍不是正常公司對照組。正式研究需要同產業對照及以公司為單位的驗證。

## 測試

\`\`\`bat
python -m unittest discover -s news_crawler/tests -v
\`\`\`

此模組不涉及網站繞過、付費牆或 CAPTCHA。網路爬取結果需在 Windows 實際查核。