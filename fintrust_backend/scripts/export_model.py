"""Train the final early-warning models on every eligible sample and write what the front-end reads.

Run from fintrust_backend (after scripts.temporal_mining has been run on the same folder):
    python -m scripts.export_model --fresh fintrust_fresh --out data/model_export [--financials features.csv]

Writes <out>/
    model_headline.joblib   headline model: all companies, announcement titles only (text_event_cluster + XGBoost)
    model_content.joblib    content model: companies with fetched MOPS bodies (body_amounts_related + RandomForest), EXPERIMENTAL
    model_card.json         features, validation metrics, training scope, limitations
    risk_scores.json        one record per sample: validated (leave-one-industry-out) score, rank and percentile inside its
                            industry, and the features that pushed the score up
The score is a RANKING signal inside an industry, not a probability and not a yes/no verdict: with 7 positives the
probabilities are not calibrated and a fixed threshold gives precision ~5% / recall 0-29%.
"""
from __future__ import annotations

import argparse, datetime as dt, json, sys
from pathlib import Path

import numpy as np

from scripts import temporal_mining as tm

MODEL_VERSION = "fintrust-early-warning-v1"
HEADLINE = dict(set="txt", cluster=True, algo="xgboost", scope="all eligible companies",
                label="標題模型（正式版）", status="validated")
CONTENT = dict(set="bd_amt", cluster=False, algo="random_forest", scope="companies with >=1 usable MOPS body",
               label="內文模型（實驗版）", status="experimental")


def _make_model(algo, y, seed=42):
    from sklearn.ensemble import RandomForestClassifier
    if algo == "random_forest":
        return RandomForestClassifier(200, max_depth=3, min_samples_leaf=2, class_weight="balanced", random_state=seed)
    from xgboost import XGBClassifier
    return XGBClassifier(n_estimators=200, max_depth=2, learning_rate=0.05, subsample=.8, colsample_bytree=.8,
                         min_child_weight=1, scale_pos_weight=float((y == 0).sum() / max(y.sum(), 1)), random_state=seed,
                         eval_metric="logloss", n_jobs=1, verbosity=0)


class Bundle:
    """imputer -> scaler -> (fold-local text clusters) -> model. Fitted on training rows only; picklable."""

    def __init__(self, spec, cols):
        self.spec, self.cols = spec, cols

    def _X(self, rows):
        return np.array([[tm.num(r[c]) for c in self.cols] for r in rows])

    def fit(self, rows, docs, seed=42):
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.cluster import KMeans
        from sklearn.decomposition import TruncatedSVD
        from sklearn.impute import SimpleImputer
        from sklearn.pipeline import make_pipeline
        from sklearn.preprocessing import StandardScaler
        y = np.array([r["y"] for r in rows])
        X = self._X(rows)
        self.prep = make_pipeline(SimpleImputer(strategy="median", keep_empty_features=True), StandardScaler()).fit(X)
        A = self.prep.transform(X)
        self.cluster = None
        if self.spec["cluster"]:
            vec = TfidfVectorizer(analyzer="char", ngram_range=(2, 3), min_df=2, sublinear_tf=True)
            U = vec.fit_transform(docs)
            if U.shape[1] >= 3:
                svd = TruncatedSVD(n_components=min(10, U.shape[1] - 1, len(rows) - 1), random_state=seed).fit(U)
                km = KMeans(min(4, len(rows)), n_init=10, random_state=seed).fit(svd.transform(U))
                self.cluster = (vec, svd, km)
        self.model = _make_model(self.spec["algo"], y, seed).fit(self._stack(A, docs), y)
        self.base = self.prep[0].statistics_  # training medians: reference row for driver attribution
        self.importance = np.asarray(self.model.feature_importances_)[:len(self.cols)]
        return self

    def _stack(self, A, docs):
        if self.cluster:
            vec, svd, km = self.cluster
            return np.c_[A, km.transform(svd.transform(vec.transform(docs)))]
        return A

    def score(self, rows, docs):
        return self.model.predict_proba(self._stack(self.prep.transform(self._X(rows)), docs))[:, 1]

    def drivers(self, row, doc, k=5):
        """Occlusion: replace one of the most important features by its training median; the score drop is its push."""
        full = self.score([row], [doc])[0]
        out = []
        for j in np.argsort(self.importance)[::-1][:12]:
            alt = dict(row)
            alt[self.cols[j]] = self.base[j]
            out.append((self.cols[j], float(full - self.score([alt], [doc])[0]), tm.num(row[self.cols[j]])))
        out.sort(key=lambda x: -x[1])
        return [dict(feature=f, push=round(d, 4), value=None if not np.isfinite(v) else float(v)) for f, d, v in out[:k] if d > 0]

    def feature_detail(self, row, doc):
        """Every feature the model reads: this company's value, the training median, and the signed score change when the value is
        replaced by that median (push > 0 raises the score, push < 0 lowers it). Same occlusion as drivers(), over all features."""
        full = self.score([row], [doc])[0]
        alts = []
        for j, c in enumerate(self.cols):
            alt = dict(row)
            alt[c] = self.base[j]
            alts.append(alt)
        drops = full - self.score(alts, [doc] * len(alts))
        top = float(self.importance.max()) or 1.0
        out = []
        for j, c in enumerate(self.cols):
            v, b = tm.num(row[c]), float(self.base[j])
            out.append(dict(feature=c, value=float(v) if np.isfinite(v) else None, typical=b if np.isfinite(b) else None,
                            push=round(float(drops[j]), 4), importance=round(float(self.importance[j]) / top, 3)))
        out.sort(key=lambda d: (-abs(d["push"]), -d["importance"], d["feature"]))
        return out


def oof_scores(spec, cols, rows, docs):
    """Leave-one-industry-out scores: what the model said about a company it had never seen, nor its industry."""
    from sklearn.model_selection import LeaveOneGroupOut
    groups = np.array([r["industry"] or r["ticker"] for r in rows])
    y = np.array([r["y"] for r in rows])
    out = np.full(len(rows), np.nan)
    for tr, te in LeaveOneGroupOut().split(np.zeros(len(rows)), y, groups):
        if len(set(y[tr])) < 2:
            continue
        b = Bundle(spec, cols).fit([rows[i] for i in tr], [docs[i] for i in tr])
        out[te] = b.score([rows[i] for i in te], [docs[i] for i in te])
    return out


LEVELS = ((95, "high", "高"), (80, "elevated", "偏高"), (50, "medium", "中等"), (0, "low", "較低"))


def to_index(score, ref):
    """0-100 display index: where the score sits among the reference scores (out-of-fold scores of every sample the model was
    validated on). 50 = typical of the reference set, 95+ = in the top 5% of it. It is a relative position, not a probability."""
    ref = np.sort(np.asarray(ref, float))
    lo, hi = np.searchsorted(ref, score, "left"), np.searchsorted(ref, score, "right")
    return round(100 * (lo + hi) / 2 / len(ref), 1)


def level_of(index):
    for floor, key, _ in LEVELS:
        if index >= floor:
            return key


def pct_in_group(rows, score, key):
    """rank 1 = highest risk; percentile 100 = highest risk of its (industry, target quarter) group."""
    res = {}
    groups = {}
    for i, r in enumerate(rows):
        groups.setdefault((r["industry"], r["target_quarter"]), []).append(i)
    for idx in groups.values():
        order = sorted(idx, key=lambda i: -score[i])
        n = len(order)
        for rank, i in enumerate(order, 1):
            res[i] = dict(rank=rank, n=n, percentile=round(100 * (n - rank + 1) / n, 1))
    return res


def build(fresh: Path, out: Path, months=24, body_cap=15, financials=None):
    import joblib
    cohort, events, status = tm.load_fresh(fresh)
    fin = tm.load_financials(financials)
    rows, evs = [], {}
    for s in cohort:
        row, ev = tm.sample_row(s, events, fin, status, months, ("mops",), None, body_cap)
        rows.append(row)
        evs[(s["ticker"], s["target_quarter"])] = ev
    use = [r for r in rows if r["eligible"]]
    cols_all = tm.feature_columns(use[0])
    docs_of = lambda rs: [" ".join(tm.clean_title(e) for e in evs[(r["ticker"], r["target_quarter"])]) for r in rs]
    sub = fresh / "details_subset.json"
    body_tickers = set(json.loads(sub.read_text(encoding="utf-8"))) if sub.exists() else {r["ticker"] for r in use}
    body_rows = [r for r in use if r["ticker"] in body_tickers and r.get("bd_n_bodies", 0) >= 1]
    out.mkdir(parents=True, exist_ok=True)

    records = {}
    cards = {}
    for key, spec, rs in (("headline", HEADLINE, use), ("content", CONTENT, body_rows)):
        cols = cols_all[spec["set"]]
        docs = docs_of(rs)
        y = np.array([r["y"] for r in rs])
        if y.sum() < 2 or not cols:
            cards[key] = dict(skipped="not enough positives or features")
            continue
        final = Bundle(spec, cols).fit(rs, docs)
        joblib.dump(dict(version=MODEL_VERSION, spec=spec, bundle=final), out / f"model_{key}.joblib")
        oof = oof_scores(spec, cols, rs, docs)
        ok = np.isfinite(oof)
        pos = pct_in_group([r for r, k in zip(rs, ok) if k], oof[ok], key)
        valid_rows = [(i, r) for i, (r, k) in enumerate(zip(rs, ok)) if k]
        for j, (i, r) in enumerate(valid_rows):
            idx = to_index(oof[i], oof[ok])
            records.setdefault((r["ticker"], r["target_quarter"]), dict(
                ticker=r["ticker"], target_quarter=r["target_quarter"], industry=r["industry"], known_case=bool(r["y"]),
                cutoff=r["cutoff"], n_events=r["n_events"]))[key] = dict(
                    score=round(float(oof[i]), 4), index=idx, level=level_of(idx), **pos[j], drivers=final.drivers(r, docs[i]))
        cards[key] = dict(spec, features=cols, n_train=len(rs), positives=int(y.sum()),
                          reference_scores=[round(float(v), 5) for v in np.sort(oof[ok])],
                          training_tickers=len({r["ticker"] for r in rs}))
    metrics = {}
    mp = Path(tm.__file__).resolve().parent.parent
    for f in sorted((mp / "data").glob("*/metrics.json"), key=lambda f: f.stat().st_mtime)[-1:]:  # newest mining run
        m = json.loads(f.read_text(encoding="utf-8"))
        for key, sec, name in (("headline", "supervised", "text_event_cluster|xgboost"),
                               ("content", "supervised_body_subset", "body_amounts_related|random_forest")):
            r = m.get(sec, {}).get("results", {}).get(name)
            if r and key in cards:
                pf = r["per_fold"]
                metrics[key] = dict(source=str(f.relative_to(mp)), macro_roc_auc=round(pf["macro_roc_auc"], 3),
                                    ci95=[round(x, 3) for x in pf["macro_roc_auc_ci95"]],
                                    permutation_p=pf["permutation_p_value"], macro_pr_auc=round(pf["macro_pr_auc"], 3),
                                    base_rate=round(pf["macro_base_rate"], 3),
                                    at_threshold_0_5=dict(precision=r["precision"], recall=r["recall"], f1=r["f1"],
                                                          accuracy=r["accuracy"]),
                                    folds=[dict(industry=x["group"], n=x["n"], best_positive_rank=x["best_positive_rank"])
                                           for x in pf["folds"]])
    card = dict(
        version=MODEL_VERSION, generated_at=dt.datetime.now().isoformat(timespec="seconds"),
        task="Rank companies of one industry by early-warning risk for the next quarter's financial-statement anomaly, "
             "using only information published before the quarter began.",
        score_meaning="index = position of the model score among the out-of-fold scores of the validation sample (0-100, 50 typical, "
                      "95+ top 5%). A relative early-warning index, not a probability and not a yes/no verdict. rank/percentile "
                      "inside the industry are kept for research views.",
        index_levels=[dict(from_index=f, level=k, label=l) for f, k, l in LEVELS],
        models={k: dict(cards[k], metrics=metrics.get(k)) for k in cards},
        validation="leave-one-industry-out; every score in risk_scores.json is out-of-fold",
        limitations=[
            "Only 7 positive cases, one per industry; confidence intervals are wide by construction.",
            "Industry labels and the control universe come from the CURRENT roster (survivorship, industry drift).",
            "Controls are provisional zeros, not verified clean.",
            "Content model is experimental: 135-company subset, two industries have only 4-5 companies in it.",
            "Fixed-threshold metrics are poor (precision ~5%, recall 0-29%); use the ranking.",
            "MOPS terms of use for bulk collection are unresolved; do not publish raw announcement text."])
    (out / "model_card.json").write_text(json.dumps(card, ensure_ascii=False, indent=2, default=float), encoding="utf-8")
    scores = sorted(records.values(), key=lambda r: (r["industry"], r["target_quarter"], r["headline"]["rank"] if "headline" in r else 9e9))
    (out / "risk_scores.json").write_text(json.dumps(dict(version=MODEL_VERSION, generated_at=card["generated_at"], scores=scores),
                                                     ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return dict(out=str(out), samples=len(scores), models=list(cards))


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--fresh", required=True)
    a.add_argument("--out", default="data/model_export")
    a.add_argument("--financials")
    a.add_argument("--months", type=int, default=24)
    a.add_argument("--body-cap", type=int, default=15)
    x = a.parse_args()
    print(json.dumps(build(Path(x.fresh), Path(x.out), x.months, x.body_cap, x.financials), ensure_ascii=False), file=sys.stderr)


if __name__ == "__main__":
    # Run through the package name so the pickled Bundle is stored as scripts.export_model.Bundle, not __main__.Bundle.
    from scripts.export_model import main as _main
    _main()
