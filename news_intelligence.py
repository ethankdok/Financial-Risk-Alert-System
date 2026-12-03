"""FinTrust financial-news signals: reproducible text ML + interpretable evidence cues.

This classifier flags *language signals*, not whether a news article is true.
Default training is a small, explicitly illustrative bootstrap corpus.  A trained,
validated human-annotation artifact can replace it via an allowlisted SHA-256.
No scraped articles, user queries, or private files are used in model training.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import pickle
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

VERSION = "news-cues-v1.0"
MAX_TEXT = 20000
TASKS = ("investment_inducement", "unverified_claim_cues")

# Hand-authored *illustrative* examples. NOT verified fake-news ground truth.
_NORMAL = [
    "公司發布最新季度財務報告，營業收入與前期相比成長百分之五。",
    "公開資訊觀測站顯示，董事會今日通過財務報表。",
    "研究員比較營業利益率及去年同期表現，尚未提出交易建議。",
    "證券交易所公告本週重大訊息與法說會行程。",
    "企業公布投資人關係簡報，揭露產能與資本支出計畫。",
    "財報附註載明應收帳款與存貨會計政策。",
    "公司說明本季自由現金流量下降的原因。",
    "新聞整理三家上市企業的月營收與主要產品。",
    "分析師提醒投資有風險，應核對財報與公告。",
    "法院判決新聞引用公開判決書及案號。",
    "官方公告表示明年度股東會將於六月舉行。",
    "媒體引述公司公開法說會中對下季的市場展望。",
    "近期股價波動，研究報告說明不確定性及風險因子。",
    "財政部公布財經統計數據及資料來源。",
    "投資教育文章提醒讀者警惕保證獲利的投資群組。",
    "警方提醒不要相信內線消息、立即匯款等詐騙話術。",
    "本報告僅說明歷史股價，不推薦任何個股。",
    "董事會決議發放現金股利，每股配發二元。",
    "金融監督機關發布最新投資人教育提醒。",
    "公司發布重大訊息澄清網路上流傳的錯誤消息。",
    "報告比較不同情境下的營收假設。",
    "新聞列出企業年度現金流量與資產負債率。",
    "市場研究報告分析半導體供需趨勢及庫存週期。",
    "證交所提供上市公司公告與財報檢索資訊。",
]
_INDUCEMENT = [
    "現在私訊我加入投資群組，保證獲利，不加入就錯過翻倍機會。",
    "限時進場，立刻買進這支飆股，晚了就追不上了。",
    "老師帶單保證賺錢，加 LINE 領取獨家股票明牌。",
    "只要先匯款到指定帳戶，就能獲得穩定高報酬。",
    "跟著這個操盤團隊梭哈買入，保證不會虧損。",
    "最後一天名額，快加入 VIP 群領取必漲清單。",
    "這檔股票明天就會漲停，現在馬上重倉。",
    "今天不買以後一定後悔，私訊領取飆股密碼。",
    "專人帶你操作，月月獲利百分之三十，請立即入金。",
    "趕快掃描 QR code 進群，獲得保證獲利的投資秘訣。",
    "跟著老師進場即可穩賺不賠，名額只剩三個。",
    "現在把資金轉到平台，專屬投資方案保證翻倍。",
    "不要再觀望，現在立即下單才能搭上這波行情。",
    "高勝率內部群組正在招收，繳費後提供買賣點。",
    "機會只有一次，想翻身立刻加好友取得買進訊號。",
    "今天限定推薦的股票，保證本金安全而且報酬優厚。",
    "看見這篇就要馬上買，不然錯失下一檔飆股。",
    "一鍵入金立即操作，老師每天帶你獲利。",
    "專家親自帶單，跟單會員保證每週正報酬。",
    "馬上出清所有持股改買推薦標的，獲利機會就在眼前。",
]
_RUMOR = [
    "聽說公司今晚會突然宣布重大併購，消息還沒公開。",
    "有朋友在公司內部，偷偷透露下周股價會暴漲。",
    "網傳董事長已經離職，但沒有附上公告連結。",
    "可靠內線消息指出公司財報其實有隱藏利多。",
    "群組流出未經證實截圖，聲稱明天會宣布停牌。",
    "匿名人士爆料公司即將被收購，官方還沒有說明。",
    "聽內部的人說財報數字早就改了，不便公開來源。",
    "某位神秘高層透露，有不能公開的重大消息。",
    "據說投資大咖已秘密入股，消息來源不方便透露。",
    "網路瘋傳未查證的新聞截圖，宣稱官方已批准重大計畫。",
    "朋友轉傳說這間公司要倒閉，新聞卻找不到來源。",
    "獨家未公開資訊指出，主管機關即將出手干預。",
    "有人爆料財報出現巨額缺口，卻沒有任何證據。",
    "匿名群友傳來截圖，聲稱公司正在準備破產。",
    "內部爆料明日將有利多，不能透露消息出處。",
    "傳聞某公司會大幅裁員，尚未看到正式公告。",
    "社群貼文聲稱這是官網的截圖，卻沒有原始網址。",
    "未證實傳言說上市公司將被下市，請大家轉發。",
    "有內線人士私下表示，董事會將公布重大決議。",
    "網友傳言企業資金已遭挪用，但找不到文件。",
]
_BOTH = [
    "內部消息說這檔一定翻倍，快私訊加群立即買入。",
    "匿名高層透露隱藏利多，今天最後機會入金跟單。",
    "獨家內線還沒公開，立刻匯款加入保證獲利計畫。",
    "有人爆料明日漲停，不要錯過現在就去買進。",
    "流出的神秘截圖顯示必漲明牌，加好友才能領取。",
    "聽說公司要併購，現在梭哈就能穩賺不賠。",
    "知情人士私下說股票明天翻倍，限時購買。",
    "未經證實的內線透露即將大利多，立即加入 VIP 群組。",
    "群組傳出秘密財報利多，保證翻倍請立刻下單。",
    "匿名專家說絕對會大漲，現在匯款加入操盤室。",
    "內部朋友透露新訂單，今天不買一定後悔。",
    "聽說官方即將發布利多，私訊老師帶單必勝。",
    "網傳財經主播的獨家明牌，立即入金保證高報酬。",
    "有人私下透露公司重大消息，快加入群組領取買點。",
    "未公開的內線公告說股價將飛漲，現在馬上買。",
]
SEED = (
    [(x, 0, 0) for x in _NORMAL]
    + [(x, 1, 0) for x in _INDUCEMENT]
    + [(x, 0, 1) for x in _RUMOR]
    + [(x, 1, 1) for x in _BOTH]
)

# Every explanation must be grounded in an actual phrase in the submitted text.
RULES: tuple[tuple[str, str, str, int, str], ...] = (
    ("guaranteed_return", "保證收益／必賺宣稱", r"保證獲利|穩賺不賠|保證不會虧|保證本金|一定翻倍|必定賺|保證高報酬|絕對會大漲", 3, "investment_inducement"),
    ("urgent_purchase", "急迫交易引導", r"限時進場|立刻買進|立即買入|現在馬上買|趕快買|快去買|最後機會|今天最後|不買一定後悔|立即下單|重倉|梭哈", 2, "investment_inducement"),
    ("private_funnel", "私密群組及帶單", r"加入投資群|加LINE|加 LINE|私訊.*(?:老師|領取|加入)|VIP\s*群|帶單|跟單|領取明牌|群組領取買點", 2, "investment_inducement"),
    ("payment", "轉帳與資金要求", r"立即匯款|先匯款|匯款到|立即入金|一鍵入金|繳費後提供|資金轉到平台", 3, "investment_inducement"),
    ("anonymous_source", "未具名／未公開消息", r"內線消息|內線人士|內部消息|未公開資訊|知情人士|匿名高層|匿名人士|神秘高層|偷偷透露|來源不方便透露", 2, "unverified_claim_cues"),
    ("unconfirmed", "傳聞或待核對內容", r"網傳|網路瘋傳|聽說|據說|傳聞|未經證實|未證實|私下透露|群組流出|爆料|不便公開來源", 1, "unverified_claim_cues"),
    ("screenshot", "來源不明截圖", r"截圖.*(?:沒有|找不到|無法).*來源|未經證實截圖|神秘截圖|流出的.*截圖|假冒.*新聞", 2, "unverified_claim_cues"),
)
NEGATED_CONTEXT = re.compile(r"不要相信|勿相信|小心|警惕|提醒.*(?:防範|識別)|警告|詐騙話術|避免|謹防|聲稱.*是假的|並非")
BUY = re.compile(r"建議買進|立刻買進|現在買入|馬上買|追價|加碼|梭哈|重倉|立即下單|投資推薦|跟單")
SELL = re.compile(r"立刻賣出|建議賣出|趕快出清|立即出清|放空|停損出場|清倉|馬上賣")
FINANCIAL_CLAIM = re.compile(r"(?:營收|獲利|毛利率|EPS|淨利|現金流|資產|負債|股利|每股盈餘|訂單|財報).{0,35}(?:\d+(?:\.\d+)?%?|\d{4}\s*年|\d{4}Q[1-4])")

def _model(rows: list[tuple[str, int, int]]) -> dict[str, Any]:
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import Pipeline
    if len(rows) < 10 or any({r[k] for r in rows} != {0, 1} for k in (1, 2)):
        raise ValueError("Both training labels require positive and negative examples.")
    models = {}
    for index, label in ((1, TASKS[0]), (2, TASKS[1])):
        pipe = Pipeline([
            ("tfidf", TfidfVectorizer(analyzer="char", ngram_range=(2, 4), min_df=1, sublinear_tf=True)),
            ("classifier", LogisticRegression(class_weight="balanced", max_iter=1000, random_state=42)),
        ])
        pipe.fit([r[0] for r in rows], [r[index] for r in rows])
        models[label] = pipe
    return models

@lru_cache(maxsize=1)
def active_model() -> tuple[dict[str, Any], dict[str, Any]]:
    path = os.getenv("FINTRUST_NEWS_MODEL_PATH", "").strip()
    expected_hash = os.getenv("FINTRUST_NEWS_MODEL_SHA256", "").strip().lower()
    if path and expected_hash:
        raw = Path(path).read_bytes()
        if hashlib.sha256(raw).hexdigest() != expected_hash:
            raise ValueError("News model artifact digest mismatch.")
        loaded = pickle.loads(raw)  # Trusted deployment-owned artifact, SHA-256 pinned.
        if not isinstance(loaded, dict) or loaded.get("schema_version") != VERSION or not all(k in loaded.get("models", {}) for k in TASKS):
            raise ValueError("Unsupported news model artifact.")
        return loaded["models"], loaded["metadata"]
    return _model(SEED), {"training_source": "illustrative_bootstrap", "validation_status": "not_externally_validated", "train_count": len(SEED), "model_version": VERSION}

def _matches(text: str) -> list[dict[str, Any]]:
    found = []
    for key, label, pattern, weight, task in RULES:
        for match in list(re.finditer(pattern, text, re.IGNORECASE))[:4]:
            start, end = match.span()
            around = text[max(0, start - 22): min(len(text), end + 22)]
            if NEGATED_CONTEXT.search(around):
                continue
            found.append({"key": key, "label": label, "task": task, "weight": weight, "excerpt": around.strip()[:90]})
    # One distinctive rule contributes once, repeated spam cannot multiply the score.
    unique = {}
    for item in found:
        unique.setdefault(item["key"], item)
    return list(unique.values())

def analyze_news(text: str) -> dict[str, Any]:
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Please provide news or investment-related text.")
    text = text.strip()
    if len(text) > MAX_TEXT:
        raise ValueError("Input exceeds 20,000 characters; select a passage to analyze.")
    models, metadata = active_model()
    hits = _matches(text)
    flags = []
    for task, label in ((TASKS[0], "投資誘導"), (TASKS[1], "傳聞／來源風險")):
        ml = float(models[task].predict_proba([text])[0][1])
        evidence = [x for x in hits if x["task"] == task]
        weight = sum(x["weight"] for x in evidence)
        # Heuristics determine strongly evidenced high alerts; ML is a supporting signal.
        if weight >= 4 and ml >= 0.35:
            level = "高"
        elif weight >= 2 or (ml >= 0.74 and weight >= 1):
            level = "中"
        elif weight or ml >= 0.83:
            level = "低"
        else:
            level = "未觀察到顯著訊號"
        flags.append({
            "key": task, "name": label, "level": level,
            "model_reference_score": round(ml, 4),
            "matched_cues": evidence,
        })
    buy, sell = bool(BUY.search(text)), bool(SELL.search(text))
    direction = "買進導向" if buy and not sell else "賣出導向" if sell and not buy else "混合交易導向" if buy and sell else "未觀察到明確交易指示"
    strongest = ("高" if any(f["level"] == "高" for f in flags)
                 else "中" if any(f["level"] == "中" for f in flags)
                 else "低" if any(f["level"] == "低" for f in flags)
                 else "無顯著訊號")
    return {
        "success": True,
        "model_version": VERSION,
        "model": {"method": "character_tfidf_logistic_regression_plus_evidence_rules",
                  "training_source": metadata.get("training_source"),
                  "validation_status": metadata.get("validation_status"),
                  "training_count": metadata.get("train_count")},
        "summary": {"level": strongest, "investment_direction": direction,
                    "financial_claim_candidate": bool(FINANCIAL_CLAIM.search(text)),
                    "truth_verdict": "requires_official_evidence"},
        "signals": flags,
        "interpretation": "文字模型辨識投資誘導與需查核的傳聞特徵；新聞真偽由官方證據查核另行判斷。",
    }

def _read_human_annotations(path: Path) -> tuple[list[tuple[str, int, int]], list[str]]:
    rows, groups = [], []
    with path.open(encoding="utf-8-sig", newline="") as f:
        for i, row in enumerate(csv.DictReader(f), 2):
            if row.get("label_source") != "human_verified":
                raise ValueError(f"Line {i}: human_verified label_source required.")
            if row.get("investment_inducement") not in {"0", "1"} or row.get("unverified_claim_cues") not in {"0", "1"}:
                raise ValueError(f"Line {i}: both binary labels required.")
            value = str(row.get("text") or "").strip()
            group = str(row.get("document_id") or "").strip()
            if len(value) < 8 or not group:
                raise ValueError(f"Line {i}: document_id and 8+ text characters required.")
            rows.append((value, int(row["investment_inducement"]), int(row["unverified_claim_cues"])))
            groups.append(group)
    return rows, groups

def train_validated_csv(csv_path: Path, artifact: Path) -> dict[str, Any]:
    """Train only from human-checked samples, grouping all sentences by document."""
    import sklearn
    from sklearn.metrics import f1_score, precision_score, recall_score
    from sklearn.model_selection import GroupShuffleSplit
    rows, groups = _read_human_annotations(csv_path)
    if len(rows) < 200 or len(set(groups)) < 40:
        raise ValueError("Training requires 200+ human-checked sentences from 40+ distinct documents.")
    tr, te = next(GroupShuffleSplit(n_splits=1, test_size=0.25, random_state=42).split(rows, groups=groups))
    train_rows = [rows[i] for i in tr]
    test_rows = [rows[i] for i in te]
    if len(test_rows) < 40 or len(set(groups[i] for i in te)) < 10:
        raise ValueError("Insufficient independent holdout documents.")
    models = _model(train_rows)
    metrics = {}
    for task, index in ((TASKS[0], 1), (TASKS[1], 2)):
        truth = [r[index] for r in test_rows]
        if set(truth) != {0, 1} or sum(truth) < 8 or len(truth)-sum(truth) < 8:
            raise ValueError(f"Holdout needs at least eight examples in each class for {task}.")
        predictions = models[task].predict([r[0] for r in test_rows])
        metrics[task] = {"f1": round(float(f1_score(truth, predictions)), 4),
                         "precision": round(float(precision_score(truth, predictions)), 4),
                         "recall": round(float(recall_score(truth, predictions)), 4)}
    # Artifacts can be audited, but they are NOT auto-promoted on passing metrics.
    metadata = {"training_source": "human_verified",
                "validation_status": "held_out_group_evaluation",
                "train_count": len(train_rows), "test_count": len(test_rows),
                "train_document_count": len(set(groups[i] for i in tr)),
                "test_document_count": len(set(groups[i] for i in te)),
                "metrics": metrics, "model_version": VERSION, "sklearn_version": sklearn.__version__,
                "annotation_sha256": hashlib.sha256(csv_path.read_bytes()).hexdigest()}
    artifact.parent.mkdir(parents=True, exist_ok=True)
    artifact.write_bytes(pickle.dumps({"schema_version": VERSION, "models": models, "metadata": metadata}, protocol=pickle.HIGHEST_PROTOCOL))
    return {"artifact": str(artifact), "sha256": hashlib.sha256(artifact.read_bytes()).hexdigest(), "metadata": metadata}

def main() -> None:
    parser = argparse.ArgumentParser(description="Train reproducible financial-news language classifiers from HUMAN-labeled CSV.")
    parser.add_argument("--annotations", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(train_validated_csv(args.annotations, args.output), ensure_ascii=False, indent=2))

if __name__ == "__main__":
    main()
