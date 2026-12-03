# FinTrust｜真實中文主張分類探索實驗（2026-12-03）

## 狀態與研究目的
**本次已執行探索訓練及獨立驗證，尚未完成「投資誘導／假新聞」的正式金融新聞人工標註驗證。不得以本次數值取代正式網站模型。**

本次先使用成功大學研究團隊 CFEVER 事實主張資料（Apache-2.0），標籤為 supports、refutes、NOT ENOUGH INFO。這些標籤依賴外部證據，**僅用主張文字的模型不能自動查證真假**；資料中亦包含政治經濟、經濟魚類等非金融新聞。

- 資料來源：https://github.com/IKMLab/CFEVER-data
- 原始資料 commit：`01395ed4a7ab125c3e131c97d33d188159d9a1da`
- 原始 train/dev：24,012 / 3,000 筆；依財經經濟高召回關鍵字篩選、去標點正規化、去重與衝突標籤排除：train 1,056、dev 143 筆。
- train 標籤：支持 461／反駁 310／證據不足 285。
- dev 標籤：支持 51／反駁 45／證據不足 47。
- 訓練資料處理：去除非關鍵字資料 22,832、過短 1、重複紀錄 122，其中 3 個正規化文字群組出現衝突標籤予以剔除。dev 排除 2,856 筆非關鍵字內容、1 筆重複紀錄。
- 字元 2–3 gram 特徵，訓練詞彙 19,548；使用原始獨立 dev，不用此 dev 調整參數。

## 已實算之結果

| 模型 | Accuracy | Macro Precision | Macro Recall | Macro F1 | 反駁類 AP |
| --- | ---: | ---: | ---: | ---: | ---: |
| Majority baseline | 0.3566 | — | — | 0.1753 | — |
| Multinomial Naive Bayes（字元 2–3 gram、Laplace 1） | **0.4825** | **0.4855** | **0.4729** | **0.4621** | **0.4171** |
| TF-IDF＋Softmax Logistic SGD（balanced、36 epochs、seed 42） | 0.3986 | 0.4190 | 0.3893 | 0.3496 | 0.3685 |

混淆矩陣真值列／預測欄的順序皆為［支持，反駁，證據不足］：

- **NB**：`[[37,9,5],[23,13,9],[18,10,19]]`。
- **Logistic SGD**：`[[36,14,1],[25,16,4],[24,18,5]]`。

NB 的反駁 Recall 為 **13/45 = 0.2889**，反映單純文字分類漏判仍多。這是使用 JavaScript V8 自行實作的確定性 N-gram NB／SGD 測試（**不是 scikit-learn 輸出**），使用者可使用對話交付的 `evaluate_cfever_claim_pilot.mjs` 和 CFEVER 官方 train/dev 檔重現。**本實驗沒有官方證據段落，也沒有部署到 /api/news/intelligence。**

## FinTrust 正式投資誘導模型仍需完成
1. Cofacts 官方資料受 Hugging Face 資料使用條款的登入同意管制，尚未取得可直接整批清洗的資料。不得繞過授權：https://huggingface.co/datasets/Cofacts/line-msg-fact-check-tw 。
2. 保留既有雙人盲審、爭議仲裁、來源追溯的程序；尚未取得真實且雙審一致的投資誘導（Y1）及可疑傳聞（Y2）正負例。
3. 準備分組 holdout、情境錯誤分析，才可計算真正的新聞誘導 Precision／Recall／F1／PR-AUC；訓練完成後手動審核模型 artifact 並部署，**不能以本次 CFEVER Macro F1 0.4621 當正式新聞模型分數**。
4. 官方主張的查核仍由 MOPS/TWSE 事實證據 API 提供，不可拿只用語氣預測的三分類結果冒充新聞真偽。

本檔案只記錄本輪真實資料基準實驗結果；未變更既有正式新聞 API、訓練權重或 Cloud Run 服務。