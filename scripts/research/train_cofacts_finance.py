"""Train a Taiwan-finance message classifier on authorized Cofacts CSV archives.

Usage: python scripts/research/train_cofacts_finance.py --data-dir /path/to/cofacts --out-dir /path/to/private-output
Install: pip install pandas scikit-learn joblib
Cofacts source: https://huggingface.co/datasets/Cofacts/line-msg-fact-check-tw
Terms: https://github.com/cofacts/opendata/blob/master/LEGAL.md
No raw texts or model artifacts should be committed automatically.
"""
import argparse
import hashlib
import json
import re
import unicodedata
from pathlib import Path
import pandas as pd
import joblib
import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.model_selection import StratifiedGroupKFold
from sklearn.pipeline import make_pipeline
from sklearn.linear_model import LogisticRegression
from sklearn.svm import LinearSVC
from sklearn.naive_bayes import ComplementNB
from sklearn.metrics import (accuracy_score, precision_score, recall_score, f1_score,
                             average_precision_score, confusion_matrix, precision_recall_curve)

LABELS = {"RUMOR": 1, "NOT_RUMOR": 0}
FIN = re.compile(r"股票|股價|股市|投資|證券|上市櫃|上市公司|上櫃公司|台股|臺股|ETF|基金|財報|營收|獲利|股利|股息|除權息|金融市場|期貨|外匯|虛擬貨幣|加密貨幣|比特幣|內線交易|金管會|證交所|公開資訊觀測站", re.I)
ATTRIBUTION = "Cofacts 真的假的 message reporting chatbot and crowd-sourced fact-checking community; CC BY-SA 4.0; https://line.me/ti/p/@cofacts"
SOURCE = "https://huggingface.co/datasets/Cofacts/line-msg-fact-check-tw"

def normalized(text):
    text = unicodedata.normalize("NFKC", str(text)).lower()
    text = re.sub(r"https?://\S+|www\.\S+", " ", text)
    return re.sub(r"\s+", "", text)

def load_table(folder, name, columns, required=True):
    for suffix in (".csv.zip", ".csv"):
        p = folder / (name + suffix)
        if p.is_file():
            d = pd.read_csv(p, dtype=str, keep_default_na=False, usecols=columns)
            h = hashlib.sha256()
            with p.open("rb") as f:
                for chunk in iter(lambda: f.read(1024 * 1024), b""):
                    h.update(chunk)
            return d, h.hexdigest()
    if required:
        raise FileNotFoundError(f"Missing authorized Cofacts archive: {name}.csv.zip")
    return None, None

def prepare(folder):
    specs = {
        "articles": ["id", "articleType", "status", "text", "createdAt"],
        "article_replies": ["articleId", "replyId", "status", "replyType"],
        "replies": ["id", "type", "reference"],
        "article_categories": ["articleId", "categoryId", "status"],
        "categories": ["id", "title", "description"],
    }
    tables, hashes = {}, {}
    for name, cols in specs.items():
        tables[name], hashes[name] = load_table(folder, name, cols, required=name in ("articles", "article_replies", "replies"))
    a = tables["articles"]
    a = a[(a.status == "NORMAL") & (a.articleType == "TEXT")].copy()
    a["norm"] = a.text.map(normalized)
    a = a[a.norm.str.len() >= 12].drop_duplicates("id")
    ar = tables["article_replies"]
    ar = ar[ar.status == "NORMAL"].merge(tables["replies"], left_on="replyId", right_on="id", validate="many_to_one")
    ar = ar[ar.articleId.isin(a.id)]
    # Require unanimous active reply types, no mismatches, and supporting reference.
    ar["valid"] = (ar.replyType == ar.type) & ar.type.isin(LABELS) & ar.reference.str.strip().ne("")
    votes = ar.groupby("articleId").agg(valid=("valid", "all"), kinds=("type", "nunique"), label=("type", "first"))
    votes = votes[votes.valid & (votes.kinds == 1)]
    frame = a.merge(votes[["label"]], left_on="id", right_index=True, validate="one_to_one")
    frame["y"] = frame.label.map(LABELS).astype(int)
    # Exact duplicates with inconsistent labels must be excluded.
    consistent = frame.groupby("norm").y.transform("nunique") == 1
    frame = frame[consistent].copy()
    finance = set()
    if tables["article_categories"] is not None and tables["categories"] is not None:
        cats = tables["categories"]
        ids = set(cats.loc[cats.title.str.contains(FIN) | cats.description.str.contains(FIN), "id"])
        ac = tables["article_categories"]
        finance = set(ac.loc[(ac.status == "NORMAL") & ac.categoryId.isin(ids), "articleId"])
    frame["finance"] = frame.text.str.contains(FIN) | frame.id.isin(finance)
    # Connected components of shared fact-check replies AND exact normalized text.
    # This reduces event leakage but does not guarantee all paraphrases share a group.
    parent = {x: x for x in frame.id}
    def root(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    def union(x, y):
        x, y = root(x), root(y)
        if x != y:
            parent[max(x, y)] = min(x, y)
    for _, block in ar[ar.articleId.isin(parent)].groupby("replyId"):
        ids = block.articleId.tolist()
        for i in ids[1:]:
            union(ids[0], i)
    for _, block in frame.groupby("norm"):
        ids = block.id.tolist()
        for i in ids[1:]:
            union(ids[0], i)
    frame["group"] = frame.id.map(root)
    frame = frame.sort_values(["createdAt", "id"]).drop_duplicates("norm").reset_index(drop=True)
    return frame, hashes, {"eligible_articles_before_label": len(a), "accepted_unique_articles": len(frame)}

def metrics(y, scores, threshold):
    pred = scores >= threshold
    return {"accuracy": float(accuracy_score(y, pred)), "precision": float(precision_score(y, pred, zero_division=0)),
            "recall": float(recall_score(y, pred, zero_division=0)), "f1": float(f1_score(y, pred, zero_division=0)),
            "average_precision": float(average_precision_score(y, scores)),
            "confusion_matrix": confusion_matrix(y, pred, labels=[0, 1]).tolist()}

def scores(model, texts):
    if hasattr(model, "decision_function"):
        return model.decision_function(texts)
    return model.predict_proba(texts)[:, 1]

def train(args):
    df, hashes, audit = prepare(args.data_dir)
    df["stratum"] = df.y.astype(str) + "_" + df.finance.astype(str)
    cv = StratifiedGroupKFold(n_splits=5, shuffle=True, random_state=42)
    folds = list(cv.split(df, df.stratum, df.group))
    test_idx, val_idx = folds[0][1], folds[1][1]
    test_all, val_all = df.iloc[test_idx], df.iloc[val_idx]
    train = df.drop(index=np.r_[test_idx, val_idx])
    assert not (set(train.group) & (set(val_all.group) | set(test_all.group)))
    assert not (set(val_all.group) & set(test_all.group))
    val, test = val_all[val_all.finance], test_all[test_all.finance]
    for name, d in (("finance training", train[train.finance]), ("finance validation", val), ("finance test", test)):
        if min(d.y.value_counts().reindex([0, 1], fill_value=0)) < args.min_per_class:
            raise RuntimeError(f"Insufficient labeled {name}: {d.y.value_counts().to_dict()}")
    candidates = {
        "logistic": lambda: LogisticRegression(class_weight="balanced", max_iter=2000, random_state=42),
        "svm": lambda: LinearSVC(class_weight="balanced", random_state=42),
        "complement_nb": lambda: ComplementNB(alpha=0.5),
    }
    best, evaluations = None, []
    for scope, subset in (("all_tw", train), ("finance_tw", train[train.finance])):
        for name, constructor in candidates.items():
            model = make_pipeline(TfidfVectorizer(analyzer="char", ngram_range=(2, 4), min_df=2,
                                                   max_features=150000, sublinear_tf=True), constructor())
            model.fit(subset.norm, subset.y)
            v = scores(model, val.norm)
            p, r, thresholds = precision_recall_curve(val.y, v)
            f1 = 2 * p[:-1] * r[:-1] / np.maximum(p[:-1] + r[:-1], 1e-12)
            threshold = float(thresholds[int(np.argmax(f1))])
            m = metrics(val.y, v, threshold)
            item = {"scope": scope, "model": name, "threshold": threshold, "train_n": len(subset), "validation": m}
            evaluations.append(item)
            rank = (m["f1"], m["average_precision"])
            if best is None or rank > best[0]:
                best = (rank, model, item)
    _, model, selected = best
    test_metrics = metrics(test.y, scores(model, test.norm), selected["threshold"])
    out = args.out_dir
    out.mkdir(parents=True, exist_ok=True)
    report = {"source": SOURCE, "attribution": ATTRIBUTION, "file_sha256": hashes,
              "audit": audit, "finance_n": int(df.finance.sum()),
              "class_counts": {name: {str(k): int(v) for k, v in d.y.value_counts().items()}
                               for name, d in (("train_all", train), ("train_finance", train[train.finance]), ("validation_finance", val), ("test_finance", test))},
              "selection": "validation F1 then AP; test only for selected model",
              "candidates": evaluations, "selected": selected, "test_finance": test_metrics,
              "limitation": "Cofacts crowd labels and finance keyword/category filtering, not independently verified financial-news ground truth. Shared-reply and exact-text groups do not eliminate all event leakage. Scores are not truth probabilities."}
    (out / "metrics.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    # Keep artifacts private until license review and independent domain validation.
    joblib.dump({"pipeline": model, "threshold": selected["threshold"], "normalization": "NFKC lower; strip URLs and whitespace", "metadata": report}, out / "candidate.joblib")
    manifest = pd.concat([train.assign(split="train"), val_all.assign(split="validation"), test_all.assign(split="test")])
    manifest["source_uri"] = "https://cofacts.tw/article/" + manifest.id
    manifest[["id", "source_uri", "createdAt", "y", "finance", "group", "split"]].to_csv(out / "private_split_manifest.csv", index=False)
    print(json.dumps(report, ensure_ascii=False, indent=2))

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--min-per-class", default=20, type=int)
    train(parser.parse_args())
