"""Cleaning, feature engineering, clustering and (when data allows) leave-one-industry-out evaluation.

Consumes the output folder of research/fresh_downloader/download_fresh.py (cohort.csv, events/<code>/<year>.json,
progress.sqlite3) or, for a smoke run, research/curated_event_candidates.jsonl.
Run from fintrust_backend:
    python -m scripts.temporal_mining --fresh fintrust_fresh --out data/mining [--financials features.csv]
    python -m scripts.temporal_mining --curated research/curated_event_candidates.jsonl --out data/mining_smoke

Rules enforced here (each one is covered by tests/test_temporal_mining.py):
  * only events with published_at <= cutoff and inside the 24-month window are used (MOPS year pages also return
    events after the cutoff; the downloader keeps them, this module drops them);
  * financial values come only from quarters whose statutory filing deadline is before the cutoff (filed_at is not
    verified by the downloader, so the deadline is the conservative rule);
  * vectorizer / SVD / KMeans / imputer / scaler are fit on training folds only;
  * no label is inferred from a missing record; missing stays NaN;
  * supervised metrics are produced only when >=3 industry groups each have a positive and a control with complete
    source coverage; otherwise the report says "blocked" and gives no score.
"""
from __future__ import annotations

import argparse, csv, json, re, sqlite3, sys
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np

from app.services import temporal_research_pipeline as p
from app.services import temporal_text_features as t
from scripts.body_features import body_asof
from scripts.gdelt_features import gdelt_asof, load_gdelt
from scripts.temporal_backfill import quarter_cutoff

TZ = p.TZ
# Train/serve parity: a feature may use a source only if that source can be queried for the whole historical window.
# Daily snapshots (TWSE/TPEx today's list, CNA free RSS) have no archive, so they are excluded from training features.
HISTORICAL_SOURCES = {"mops", "cna_licensed", "cnyes_licensed", "gdelt_gkg", "curated"}
SNAPSHOT_ONLY_SOURCES = {"twse", "tpex", "cna_rss"}
OK_STATUS = {"parsed_unreconciled", "explicit_empty", "listing_parsed", "source_reported_empty"}
TOPICS = list(p.TOPICS)
FIN_COLS = ["DSRI", "GMI", "AQI", "SGI", "DEPI", "SGAI", "LVGI", "TATA", "RSST", "CH_REC", "CH_INV", "SOFT_ASSETS",
            "CH_CS", "CH_ROA", "ISSUE", "M_Score", "F_Score"]


# ----------------------------------------------------------------------------- time rules
def quarter_end(period: str) -> date:
    y, m = int(period[:4]), 3 * int(period[-1])
    return date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)


def filing_deadline(period: str) -> date:
    """Q1-Q3 reports are due 45 days after quarter end, the annual (Q4) report 90 days."""
    return quarter_end(period) + timedelta(days=90 if period.endswith("Q4") else 45)


def usable_period(period: str, cutoff: datetime) -> bool:
    return filing_deadline(period) < cutoff.astimezone(TZ).date()


# ----------------------------------------------------------------------------- loading
def to_event(source, ticker, title, text, ts, url):
    try:
        url = p.safe_url(url)
    except ValueError:
        url = "https://mops.twse.com.tw/"
    return p.event(source, ticker, title, text, ts, url, {})


def _detail_key(raw_row):
    """(spoke_date, spoke_time, seq_no) from the listing row's 詳細資料 button, matching fetch_details.py."""
    g = lambda k: (re.search(k + r"\.value='([^']*)'", raw_row or "") or [None, ""])[1]
    return (g("spoke_date"), g("spoke_time"), g("seq_no"))


def load_fresh(root: Path, codes=None):
    cohort = list(csv.DictReader(open(root / "cohort.csv", encoding="utf-8-sig")))
    events: dict[str, list] = {}
    for f in sorted((root / "events").glob("*/*.json")):
        code = f.parent.name
        if codes is not None and code not in codes:
            continue  # a live score needs the asked companies only, not the whole research folder
        bodies = {}  # optional MOPS body text written by fetch_details.py; listing-only events keep text=""
        for d in (root / "details" / code).glob("*.json") if (root / "details" / code).is_dir() else []:
            j = json.loads(d.read_text(encoding="utf-8"))
            bodies[(j["spoke_date"], j["spoke_time"], j["seq_no"])] = j["text"]
        for r in json.loads(f.read_text(encoding="utf-8")):
            # Headline pipeline sees titles only; the body is kept aside (body_text) for the bd_* features, so a company
            # with many fetched bodies cannot look different in the headline features.
            ev = to_event("mops", code, r["title"], "", r["published_at"], r.get("source_url", ""))
            ev["body_text"] = bodies.get(_detail_key(r.get("raw_row")), "")
            events.setdefault(code, []).append(ev)
    status = {}
    db = root / "progress.sqlite3"
    if db.exists():
        with sqlite3.connect(db) as c:
            status = {k: s for k, s in c.execute("SELECT key,status FROM jobs WHERE key LIKE 'mops:%'")}
    return cohort, events, status


def load_curated(path: Path):
    events: dict[str, list] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        ts = p.published(r["published_date"])
        events.setdefault(r["ticker"], []).append(to_event("curated", r["ticker"], r["title"], r.get("summary", ""), ts, r.get("source_url", "")))
    cohort = [dict(ticker=k, target_quarter=v[0], y="1", industry="", label_status="project_case") for k, v in p.CASES.items()]
    return cohort, events, {}


def as_cov(status):
    """Coverage lookup: callable(ticker, months)->list of statuses. A dict keyed 'mops:<code>:<year>' (downloader
    output) is wrapped; the research Store provides a per-month callable (see store_loader)."""
    if callable(status):
        return status
    return lambda ticker, months: [status.get(f"mops:{ticker}:{y}", "not_collected") for y in sorted({int(m[:4]) for m in months})]


def store_loader(store, samples):
    """Cohort/events/coverage straight from the API's research Store (same data the /research/temporal endpoints fill)."""
    events, latest = {}, {}
    for tk in sorted({s["ticker"] for s in samples}):
        events[tk] = store.read("events", tk)
        cov = {}
        for c in sorted(store.read("coverage", tk), key=lambda c: c["checked_at"]):
            if c["source"] == "mops":
                cov[c["window"]] = c["status"]
        latest[tk] = cov
    cohort = [dict(ticker=s["ticker"], target_quarter=s["target_quarter"], y=str(s["y"]), industry=s.get("industry") or "")
              for s in samples if s.get("y") in (0, 1)]
    return cohort, events, (lambda tk, months: [latest.get(tk, {}).get(m, "not_collected") for m in months])


def financials_from_rows(rows):
    out: dict[str, list] = {}
    for r in rows or []:
        out.setdefault(str(r["code"]), []).append({k: str(v) for k, v in r.items()})
    return out


def load_financials(path):
    if not path:
        return {}
    out: dict[str, list] = {}
    for r in csv.DictReader(open(path, encoding="utf-8-sig")):
        out.setdefault(r["code"], []).append(r)
    return out


# ----------------------------------------------------------------------------- features
def window_events(events, cutoff, months=24):
    first = p.month_starts(cutoff, months)[0]
    lo = datetime(int(first[:4]), int(first[5:]), 1, tzinfo=TZ)
    return t.dedup([e for e in events if lo <= t.timestamp(e) <= cutoff.astimezone(TZ)])


def num(x):
    try:
        v = float(x)
        return v if np.isfinite(v) else np.nan
    except (TypeError, ValueError):
        return np.nan


def financial_asof(rows, cutoff):
    usable = sorted((r for r in rows if usable_period(r["period"], cutoff)), key=lambda r: r["period"])
    out = {f"fin_{c}": np.nan for c in FIN_COLS}
    out.update(fin_period="", fin_M_Score_delta=np.nan, fin_F_Score_delta=np.nan)
    if usable:
        last = usable[-1]
        out.update({f"fin_{c}": num(last.get(c)) for c in FIN_COLS}, fin_period=last["period"])
        if len(usable) > 1:
            out["fin_M_Score_delta"] = num(last.get("M_Score")) - num(usable[-2].get("M_Score"))
            out["fin_F_Score_delta"] = num(last.get("F_Score")) - num(usable[-2].get("F_Score"))
    return out


def sample_row(s, events, fin, status, months=24, sources=("mops",), gdelt=None, body_cap=15, cutoff=None):
    """cutoff=None is the research rule (day before the target quarter). A live score passes an earlier cutoff (today), so the
    very same feature code produces the row; only the window end moves."""
    cutoff = cutoff or quarter_cutoff(s["target_quarter"])
    every = window_events(events.get(s["ticker"], []), cutoff, months)
    ev = [e for e in every if e["source"] in sources]
    cov = as_cov(status)(s["ticker"], p.month_starts(cutoff, months))
    row = dict(ticker=s["ticker"], target_quarter=s["target_quarter"], y=int(s["y"]), industry=s.get("industry", ""),
               cutoff=cutoff.isoformat(), n_events=len(ev), source_coverage="|".join(cov),
               coverage_blockers="|".join(sorted({c for c in cov if c not in OK_STATUS})),
               eligible=bool(ev) and bool(cov) and all(c in OK_STATUS for c in cov))
    for src in sorted({e["source"] for e in every} | set(sources)):  # visibility into what each source contributed
        mo = {t.timestamp(e).strftime("%Y-%m") for e in every if e["source"] == src}
        row[f"src_{src}_events"] = sum(e["source"] == src for e in every)
        row[f"src_{src}_months_with_data"] = len(mo)
    asof = t.features_asof(ev, cutoff)
    row.update({k: asof[k] for k in t.FIELDS})
    for days in (30, 90, 180, 365):
        w = [e for e in ev if t.timestamp(e) > cutoff.astimezone(TZ) - timedelta(days=days)]
        a = t.aggregate(w)
        row.update({f"w{days}_{k}": a[k] for k in t.FIELDS}, **{f"w{days}_n": len(w)})
        c = Counter(x for e in w for x in e["topics"])
        row.update({f"w{days}_topic_{k}": c[k] for k in TOPICS})
    row.update(body_asof(ev, cutoff, body_cap))
    row.update(financial_asof(fin.get(s["ticker"], []), cutoff))
    if gdelt is not None:  # numeric tone only; never changes eligibility, which stays decided by MOPS coverage
        row.update(gdelt_asof(gdelt.get(s["ticker"], []), cutoff, months))
    return row, ev


def monthly_panel(s, events, status, months=24, sources=("mops",)):
    cutoff = quarter_cutoff(s["target_quarter"])
    allv = [e for e in events.get(s["ticker"], []) if e["source"] in sources and t.timestamp(e) <= cutoff.astimezone(TZ)]
    out = []
    for m in p.month_starts(cutoff, months):
        y, mo = int(m[:4]), int(m[5:])
        edge = min(cutoff.astimezone(TZ), datetime(y + (mo == 12), mo % 12 + 1, 1, tzinfo=TZ) - timedelta(microseconds=1))
        inm = t.dedup([e for e in allv if t.timestamp(e).strftime("%Y-%m") == m])
        a = t.features_asof(t.dedup(allv), edge)
        c = Counter(x for e in inm for x in e["topics"])
        out.append(dict(ticker=s["ticker"], target_quarter=s["target_quarter"], month=m, events_in_month=len(inm),
                        mops_status=as_cov(status)(s["ticker"], [m])[0],
                        **{k: a[k] for k in t.FIELDS}, **{f"topic_{k}": c[k] for k in TOPICS}))
    return out


# ----------------------------------------------------------------------------- clustering
def clean_title(e):
    return re.sub(r"\d+", "NUM", t.normalized(e["title"]))


def cluster_report(docs, seed=42):
    from sklearn.cluster import AgglomerativeClustering, KMeans
    from sklearn.decomposition import TruncatedSVD
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.metrics import calinski_harabasz_score, davies_bouldin_score, silhouette_score
    from sklearn.preprocessing import normalize
    if len(docs) < 12:
        return {"blocked": f"only {len(docs)} documents"}, None
    X = TfidfVectorizer(analyzer="char", ngram_range=(2, 3), min_df=2, sublinear_tf=True).fit_transform(docs)
    Z = normalize(TruncatedSVD(n_components=max(2, min(50, X.shape[1] - 1, X.shape[0] - 1)), random_state=seed).fit_transform(X))
    res, best = {}, None
    for name, make in (("kmeans", lambda k: KMeans(k, n_init=10, random_state=seed)),
                       ("hierarchical_ward", lambda k: AgglomerativeClustering(n_clusters=k))):
        rows = []
        for k in range(2, min(9, len(docs) // 3) + 1):
            lab = make(k).fit_predict(Z)
            if len(set(lab)) < 2:
                continue
            rows.append(dict(k=k, silhouette=float(silhouette_score(Z, lab)), davies_bouldin=float(davies_bouldin_score(Z, lab)),
                             calinski_harabasz=float(calinski_harabasz_score(Z, lab)), labels=lab.tolist()))
        if rows:
            top = max(rows, key=lambda r: r["silhouette"])
            res[name] = {k: v for k, v in top.items() if k != "labels"}
            if name == "kmeans":
                best = top["labels"]
    return res, best


# ----------------------------------------------------------------------------- supervised (fold-local)
def metrics(y, prob, thr=0.5):
    from sklearn.metrics import (accuracy_score, average_precision_score, balanced_accuracy_score, confusion_matrix,
                                 f1_score, precision_score, recall_score, roc_auc_score)
    pred = (prob >= thr).astype(int)
    return dict(accuracy=accuracy_score(y, pred), balanced_accuracy=balanced_accuracy_score(y, pred),
                precision=precision_score(y, pred, zero_division=0), recall=recall_score(y, pred, zero_division=0),
                f1=f1_score(y, pred, zero_division=0), roc_auc=roc_auc_score(y, prob), pr_auc=average_precision_score(y, prob),
                positives=int(y.sum()), n=len(y), confusion_matrix=confusion_matrix(y, pred, labels=[0, 1]).tolist())


def _auc(y, s):
    """ROC-AUC as the Mann-Whitney statistic (ties get half credit); equals sklearn's roc_auc_score, ~30x faster for the
    thousands of permutation draws."""
    from scipy.stats import rankdata
    r = rankdata(s)
    n1 = int(y.sum())
    n0 = len(y) - n1
    return (r[y == 1].sum() - n1 * (n1 + 1) / 2) / (n1 * n0)


def fold_report(y, score, groups, seed=42, n_boot=1000, n_perm=1000):
    """Scores from different leave-one-industry-out folds are not comparable, so pooling them (the old way) can even
    give a majority-class dummy a ROC-AUC far from 0.5. Here every industry fold is scored alone: how high does the
    positive rank among its own same-industry controls? Folds are then averaged, with a bootstrap CI over folds and a
    permutation p-value (scores shuffled inside each fold)."""
    from sklearn.metrics import average_precision_score, roc_auc_score
    from scipy.stats import rankdata
    rng = np.random.default_rng(seed)
    folds = []
    for g in sorted(set(groups)):
        i = groups == g
        if y[i].sum() > 0 and (1 - y[i]).sum() > 0:
            rk = rankdata(-score[i], method="average")  # 1 = highest risk score in this industry
            folds.append(dict(group=str(g), n=int(i.sum()), positives=int(y[i].sum()), best_positive_rank=float(rk[y[i] == 1].min()),
                              roc_auc=float(roc_auc_score(y[i], score[i])),
                              pr_auc=float(average_precision_score(y[i], score[i])), base_rate=float(y[i].mean())))
    if not folds:
        return {"folds": [], "note": "no fold has both classes"}
    auc = np.array([f["roc_auc"] for f in folds])
    pr = np.array([f["pr_auc"] for f in folds])
    base = np.array([f["base_rate"] for f in folds])
    boot = [auc[rng.integers(0, len(auc), len(auc))].mean() for _ in range(n_boot)]
    idx = [np.where((groups == f["group"]) )[0] for f in folds]
    perm = []
    for _ in range(n_perm):
        a = [_auc(y[ix], rng.permutation(score[ix])) for ix in idx]
        perm.append(np.mean(a))
    obs = float(auc.mean())
    # rank-normalised pooled score: within-fold percentile, comparable across folds
    pooled = np.zeros(len(y))
    for g in set(groups):
        i = groups == g
        pooled[i] = rankdata(score[i]) / i.sum()
    return dict(folds=folds, n_folds=len(folds),
                macro_roc_auc=obs, macro_roc_auc_ci95=[float(np.percentile(boot, 2.5)), float(np.percentile(boot, 97.5))],
                macro_pr_auc=float(pr.mean()), macro_base_rate=float(base.mean()),
                permutation_p_value=float((np.sum(np.array(perm) >= obs) + 1) / (n_perm + 1)),
                pooled_rank_roc_auc=float(roc_auc_score(y, pooled)), pooled_rank_pr_auc=float(average_precision_score(y, pooled)),
                note="CI resamples industry folds; with ~7 positives it is wide by construction.")


def feature_columns(row):
    """Which columns belong to which feature set. Shared by evaluation and the model export so they cannot drift apart."""
    cov = [c for c in row if c == "bd_n_bodies" or c.endswith("_body_share")]  # how much body text was fetched, not what it says
    bd_all = [c for c in row if c.startswith("bd_") and c not in cov]
    return dict(
        txt=[c for c in row if c in t.FIELDS or re.match(r"w\d+_", c)],
        fin=[c for c in row if c.startswith("fin_") and c != "fin_period"],
        gd=[c for c in row if c.startswith("gd_") and c != "gd_total_n"],
        act=[c for c in row if re.fullmatch(r"w\d+_n", c)],
        cov=cov, bd_all=bd_all,
        bd_tax=[c for c in bd_all if re.search(r"_cat_|_nonroutine|burst", c) and re.search(r"w(90|365)_|burst", c)],
        bd_text=[c for c in bd_all if re.search(r"_tone_|drift_", c)],                 # wording only
        bd_amt=[c for c in bd_all if re.search(r"_amount|_pct_|_related_|_counterparties", c)])  # grows with the number of bodies


def evaluate(rows, ev_by_sample, seed=42, include_body=False, n_boot=1000, n_perm=1000, label=""):
    """Leave-one-industry-out. Industry (not target quarter) is the group so a control company never sits in both
    train and test, and cases sharing an industry are held out together."""
    from sklearn.cluster import KMeans
    from sklearn.decomposition import TruncatedSVD
    from sklearn.dummy import DummyClassifier
    from sklearn.ensemble import RandomForestClassifier
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.impute import SimpleImputer
    from sklearn.linear_model import LogisticRegression
    from sklearn.model_selection import LeaveOneGroupOut
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    from sklearn.svm import SVC

    use = [r for r in rows if r["eligible"]]
    groups = np.array([r["industry"] or r["ticker"] for r in use])
    ok = [g for g in set(groups) if {r["y"] for r, gg in zip(use, groups) if gg == g} == {0, 1}]
    if len(ok) < 3:
        return {"blocked": f"{len(ok)} industry groups with both a positive and a control and complete coverage; need >=3"}
    keep = np.isin(groups, ok)
    use = [r for r, k in zip(use, keep) if k]
    groups = groups[keep]
    y = np.array([r["y"] for r in use])
    cols = feature_columns(use[0])
    txt_cols, fin_cols, gd_cols = cols["txt"], cols["fin"], cols["gd"]
    docs = [" ".join(clean_title(e) for e in ev_by_sample[(r["ticker"], r["target_quarter"])]) for r in use]
    mat = lambda cols_: np.array([[num(r[c]) for c in cols_] for r in use])
    sets = {"text_event": (mat(txt_cols), False), "text_event_cluster": (mat(txt_cols), True)}
    # Confound check: does plain announcement volume (company size / activity) already explain the ranking?
    act_cols, cov_cols = cols["act"], cols["cov"]
    bd_all, bd_tax, bd_text, bd_amt = cols["bd_all"], cols["bd_tax"], cols["bd_text"], cols["bd_amt"]
    if act_cols:
        sets["activity_only"] = (mat(act_cols), False)
    if include_body and bd_all and np.isfinite(mat(bd_all)).any():
        sets["body_coverage_only"] = (mat(cov_cols), False)
        sets["body_event_types"] = (mat(bd_tax), False)
        sets["body_tone_drift"] = (mat(bd_text), False)
        sets["body_amounts_related"] = (mat(bd_amt), False)
        sets["body_all"] = (mat(bd_all), False)
        sets["text_event+body_all"] = (np.c_[mat(txt_cols), mat(bd_all)], False)
    if gd_cols and np.isfinite(mat(gd_cols)).any():
        sets["gdelt_tone"] = (mat(gd_cols), False)
        sets["text_event+gdelt_tone"] = (np.c_[mat(txt_cols), mat(gd_cols)], False)
    if fin_cols and np.isfinite(mat(fin_cols)).any():
        sets["financial"] = (mat(fin_cols), False)
        sets["financial+text_event"] = (np.c_[mat(fin_cols), mat(txt_cols)], False)
    models = {"dummy_prior": DummyClassifier(strategy="prior"),
              "logreg_l2": LogisticRegression(C=.2, class_weight="balanced", max_iter=2000),
              "svm_linear": SVC(C=.5, kernel="linear", class_weight="balanced"),
              "random_forest": RandomForestClassifier(200, max_depth=3, min_samples_leaf=2, class_weight="balanced", random_state=seed)}
    try:
        from xgboost import XGBClassifier
        pos_w = float((y == 0).sum() / max(y.sum(), 1))
        models["xgboost"] = XGBClassifier(n_estimators=200, max_depth=2, learning_rate=0.05, subsample=.8, colsample_bytree=.8,
                                          min_child_weight=1, scale_pos_weight=pos_w, random_state=seed, eval_metric="logloss",
                                          n_jobs=1, verbosity=0)
    except ImportError:
        pass  # optional dependency; reported in run_config
    out = {"groups": sorted(ok), "n": len(y), "positives": int(y.sum()), "imbalance": "class_weight only (SMOTE not used)", "results": {}}
    preds = []
    out["_predictions"] = preds
    for sname, (X, cluster) in sets.items():
        for mname, model in models.items():
            if mname == "dummy_prior" and sname != "text_event":
                continue
            oof = np.zeros(len(y))
            for tr, te in LeaveOneGroupOut().split(X, y, groups):
                if len(set(y[tr])) < 2:
                    oof[te] = y[tr].mean()
                    continue
                prep = make_pipeline(SimpleImputer(strategy="median", keep_empty_features=True), StandardScaler()).fit(X[tr])
                A, B = prep.transform(X[tr]), prep.transform(X[te])
                if cluster:  # fold-local text clustering: fit on training samples' documents only
                    vec = TfidfVectorizer(analyzer="char", ngram_range=(2, 3), min_df=2, sublinear_tf=True)
                    U = vec.fit_transform([docs[i] for i in tr])
                    if U.shape[1] >= 3:
                        svd = TruncatedSVD(n_components=min(10, U.shape[1] - 1, len(tr) - 1), random_state=seed).fit(U)
                        km = KMeans(min(4, len(tr)), n_init=10, random_state=seed).fit(svd.transform(U))
                        f = lambda idx: km.transform(svd.transform(vec.transform([docs[i] for i in idx])))
                        A, B = np.c_[A, f(tr)], np.c_[B, f(te)]
                m = model.__class__(**model.get_params()).fit(A, y[tr])
                oof[te] = m.predict_proba(B)[:, 1] if hasattr(m, "predict_proba") else 1 / (1 + np.exp(-np.clip(m.decision_function(B), -50, 50)))
            res = metrics(y, oof)
            res["per_fold"] = fold_report(y, oof, groups, seed, n_boot, n_perm)
            print(f"[{label or 'all'}] {sname}|{mname}: macro AUC {res['per_fold'].get('macro_roc_auc', float('nan')):.3f}", file=sys.stderr, flush=True)
            out["results"][f"{sname}|{mname}"] = res
            for r, sc, g in zip(use, oof, groups):
                preds.append(dict(feature_set=sname, model=mname, ticker=r["ticker"], target_quarter=r["target_quarter"],
                                  industry=g, y=r["y"], score=float(sc)))
    return out


# ----------------------------------------------------------------------------- driver
def _xgb_version():
    try:
        import xgboost
        return xgboost.__version__
    except ImportError:
        return "not installed, model skipped"


def write_csv(path, rows):
    if not rows:
        return
    cols = list(dict.fromkeys(k for r in rows for k in r))
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, cols)
        w.writeheader()
        w.writerows(rows)


def run(cohort, events, status, fin, out: Path, months=24, sources=("mops",), gdelt=None, body_cap=15, body_tickers=None, n_boot=1000, n_perm=1000, min_bodies=1):
    bad = set(sources) & SNAPSHOT_ONLY_SOURCES
    if bad or not set(sources) <= HISTORICAL_SOURCES | SNAPSHOT_ONLY_SOURCES:
        raise ValueError(f"sources {sorted(bad) or sorted(set(sources) - HISTORICAL_SOURCES)} cannot be used as training features: "
                         "no queryable history, so training and live queries would see different data")
    out.mkdir(parents=True, exist_ok=True)
    rows, evs, panel = [], {}, []
    for s in cohort:
        row, ev = sample_row(s, events, fin, status, months, tuple(sources), gdelt, body_cap)
        rows.append(row)
        evs[(s["ticker"], s["target_quarter"])] = ev
        panel += monthly_panel(s, events, status, months, tuple(sources))
    if body_tickers is None:
        body_tickers = {r["ticker"] for r in rows if r.get("bd_n_bodies", 0) > 0}
        body_src = "tickers with at least one usable body"
    else:
        body_src = "details_subset.json written by fetch_details.py"
    sub_rows = [r for r in rows if r["ticker"] in body_tickers and r.get("bd_n_bodies", 0) >= min_bodies]
    docs, owners = [], []
    for k, ev in evs.items():
        for e in ev:
            docs.append(clean_title(e))
            owners.append(k)
    cl, labels = cluster_report(docs)
    if labels:
        write_csv(out / "event_clusters.csv", [dict(ticker=o[0], target_quarter=o[1], cluster=l, text=d) for o, l, d in zip(owners, labels, docs)])
    seen = Counter(e["source"] for es in events.values() for e in es)
    report = dict(feature_sources=list(sources) + (["gdelt_gkg"] if gdelt else []), sources_seen_in_store=dict(seen),
                  unused_sources=sorted(set(seen) - set(sources)),
                  scope=f"{len(rows)} samples ({sum(r['y'] for r in rows)} positive), window {months} months, as-of cutoff enforced",
                  eligible_samples=sum(r["eligible"] for r in rows), events_used=len(docs),
                  excluded_samples=[dict(ticker=r["ticker"], target_quarter=r["target_quarter"], y=r["y"],
                                         reason=r["coverage_blockers"] or "no events in window")
                                    for r in rows if not r["eligible"]][:200],
                  clustering=cl, supervised=evaluate(rows, evs, n_boot=n_boot, n_perm=n_perm, label="all companies, headline features"),
                  supervised_body_subset=evaluate(sub_rows, evs, include_body=True, n_boot=n_boot, n_perm=n_perm, label="body subset"),
                  body_subset=dict(rule=f"companies whose bodies were fetched ({body_src}); body features use at most {body_cap} bodies "
                                       f"per sample, 365 days, risk-named titles, >=60 chars, same-day duplicates once; samples with fewer than {min_bodies} usable bodies are left out",
                                   samples=len(sub_rows), positives=sum(r["y"] for r in sub_rows),
                                   tickers=sorted({r["ticker"] for r in sub_rows})), training_ready=False,
                  caveats=["MOPS rows are headlines only; observed counts are lower bounds.",
                           "Controls are provisional zeros; Y labels of controls are not verified.",
                           "Financial columns use statutory-deadline availability, not verified filed_at.",
                           "GDELT columns (gd_*) are numeric tone of English-organisation-name matches; counts are lower bounds.",
                           "Body features (bd_*) use a body only where fetch_details.py has fetched it; bd_w*_body_share reports coverage."])
    sup = report["supervised"]
    write_csv(out / "predictions.csv", sup.pop("_predictions", []) if isinstance(sup, dict) else [])
    subr = report["supervised_body_subset"]
    write_csv(out / "predictions_body_subset.csv", subr.pop("_predictions", []) if isinstance(subr, dict) else [])
    import platform, sklearn, scipy, datetime as _dt
    (out / "run_config.json").write_text(json.dumps(dict(
        run_at=_dt.datetime.now().isoformat(timespec="seconds"), seed=42, months=months, sources=list(sources), gdelt=bool(gdelt),
        imbalance="class_weight=balanced; SMOTE not used", validation="leave-one-industry-out, scored per fold",
        python=platform.python_version(), numpy=np.__version__, sklearn=sklearn.__version__, scipy=scipy.__version__,
        models=dict(logreg_l2="LogisticRegression(C=.2,class_weight=balanced)", svm_linear="SVC(C=.5,linear,class_weight=balanced)",
                    random_forest="RandomForest(200,max_depth=3,min_samples_leaf=2,class_weight=balanced)", dummy_prior="prior",
                    xgboost=("XGBClassifier(200 trees,max_depth=2,lr=.05,scale_pos_weight=neg/pos) " + _xgb_version()))),
        ensure_ascii=False, indent=2), encoding="utf-8")
    write_csv(out / "samples_features.csv", rows)
    write_csv(out / "panel_monthly.csv", panel)
    (out / "metrics.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, default=float), encoding="utf-8")
    return report


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = a.add_mutually_exclusive_group(required=True)
    g.add_argument("--fresh")
    g.add_argument("--curated")
    a.add_argument("--financials")
    a.add_argument("--out", default="data/mining")
    a.add_argument("--months", type=int, default=24)
    a.add_argument("--n-boot", type=int, default=1000, help="bootstrap draws over industry folds (200 for a quick look)")
    a.add_argument("--n-perm", type=int, default=1000, help="permutation draws for the p-value (200 for a quick look)")
    a.add_argument("--min-bodies", type=int, default=1, help="body subset keeps only samples with at least N usable bodies")
    a.add_argument("--body-cap", type=int, default=15, help="at most N bodies per sample (365 days, risk-named titles); same for every company")
    a.add_argument("--gdelt", action="store_true", help="add GDELT tone features from <fresh>/gdelt_news_candidates.jsonl (needs --fresh)")
    a.add_argument("--sources", help="comma list of event sources used as features (default: mops; curated for --curated)")
    x = a.parse_args()
    sources = tuple((x.sources or ("curated" if x.curated else "mops")).split(","))
    cohort, events, status = load_fresh(Path(x.fresh)) if x.fresh else load_curated(Path(x.curated))
    gd = load_gdelt(Path(x.fresh)) if (x.gdelt and x.fresh) else None
    if x.gdelt and not gd:
        raise SystemExit("--gdelt given but no usable <fresh>/gdelt_news_candidates.jsonl rows; run download_news.py --execute first")
    sub = Path(x.fresh) / "details_subset.json" if x.fresh else None
    body_tickers = set(json.loads(sub.read_text(encoding="utf-8"))) if sub and sub.exists() else None
    print(json.dumps(run(cohort, events, status, load_financials(x.financials), Path(x.out), x.months, sources, gd, x.body_cap, body_tickers, x.n_boot, x.n_perm, x.min_bodies),
                     ensure_ascii=False, indent=2, default=float))


if __name__ == "__main__":
    main()
