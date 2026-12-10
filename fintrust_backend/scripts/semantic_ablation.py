"""Does tone / semantic text information add anything to the headline model? Leave-one-industry-out ablation.

Run from fintrust_backend on the research download folder (the one with the full cohort.csv, events/ and progress.sqlite3):
    python -m scripts.semantic_ablation --fresh fintrust_fresh --encoder BAAI/bge-small-zh-v1.5 --out data/semantic_ablation.json
    python -m scripts.semantic_ablation --fresh fintrust_fresh --encoder hash        # plumbing check, no model download

Arms (all trained and scored exactly like the production headline model: export_model.Bundle, XGBoost, class_weight only, no SMOTE):
    baseline         the 92-ish text_event columns + fold-local title clusters   (what is deployed)
    +tone6           the six sentiment/tone fields of the teammate's News RF7 model, computed from MOPS announcement titles
                     (the deployed model has them empty: the original code only reads non-official news sources)
    +semantic        label-free semantic axes: max cosine similarity between the announcement titles of a window and short
                     descriptions of eight risk concepts, from a pretrained Chinese sentence encoder
    +tone6+semantic  both
    tone6 / semantic the added columns alone
    activity only    announcement counts alone (control: the maximum similarity grows with the number of titles, so a gain of 'semantic only'
                     over chance may be volume, not meaning; compare the two)
Nothing here is fitted on labels except the model itself, and every fold excludes the held-out industry, so a column cannot
learn the positives by name. With 7 positives the confidence intervals are wide: report them, do not oversell a difference.
The output contains announcement titles of the research sample: keep it local, do not publish it (MOPS terms are unresolved).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from datetime import timedelta
from pathlib import Path

import numpy as np

from scripts import export_model as ex
from scripts import temporal_mining as tm
from scripts.semantic_signals import ANCHORS, HashEncoder, best_axis, unit  # one definition of the concepts for the experiment and for serving

TONE_FIELDS = ("negative_news_ratio", "sentiment_mean", "sentiment_change", "uncertainty_tone", "litigious_tone", "sentiment_volatility")
TONE_WINDOWS = (30, 90, 180, 365)
SEM_WINDOWS = (90, 365)
THRESHOLDS = (0.60, 0.65, 0.70, 0.75, 0.80)


def load_encoder(name: str):
    if name == "hash":
        return HashEncoder()
    try:
        from fastembed import TextEmbedding  # onnxruntime, no torch
        model = TextEmbedding(model_name=name)
        return lambda texts: np.array(list(model.embed(list(texts))))
    except ImportError:
        pass
    try:
        from sentence_transformers import SentenceTransformer
        model = SentenceTransformer(name)
        return lambda texts: np.asarray(model.encode(list(texts), normalize_embeddings=True, batch_size=64))
    except ImportError as exc:
        raise SystemExit("Install one of:  pip install fastembed   |   pip install sentence-transformers  (or use --encoder hash)") from exc


def embed(texts, encoder, cache: Path | None):
    """Unit-length vectors for unique texts; a cache file keeps a re-run from encoding again."""
    texts = sorted(set(texts))
    known = {}
    if cache and cache.exists():
        z = np.load(cache, allow_pickle=False)
        known = dict(zip(z["texts"].tolist(), z["vecs"]))
    todo = [x for x in texts if x not in known]
    for i in range(0, len(todo), 256):
        chunk = todo[i:i + 256]
        for x, v in zip(chunk, encoder(chunk)):
            known[x] = np.asarray(v, float)
        print(f"encoded {min(i + 256, len(todo))}/{len(todo)}", file=sys.stderr, flush=True)
    if cache and todo:
        cache.parent.mkdir(parents=True, exist_ok=True)
        np.savez(cache, texts=np.array(list(known)), vecs=np.array([known[k] for k in known]))
    return {x: unit(known[x]) for x in texts}


def _window(events, cutoff, days):
    lo = cutoff.astimezone(tm.TZ) - timedelta(days=days)
    return [e for e in events if lo < tm.t.timestamp(e) <= cutoff.astimezone(tm.TZ)]


def tone_columns(events, cutoff):
    """The teammate's tone fields, computed from MOPS titles: the aggregator treats the rows as 'news' (non-official)."""
    as_news = lambda rows: [dict(e, source="mops_title") for e in rows]
    out = {}
    for d in TONE_WINDOWS:
        cur = _window(events, cutoff, d)
        prev = [e for e in _window(events, cutoff - timedelta(days=d), d)]
        a = tm.t.aggregate(as_news(cur), as_news(prev))
        out.update({f"tone_w{d}_{k}": a[k] for k in TONE_FIELDS})
    return out


def semantic_columns(events, cutoff, vec, axes, with_nearest=False):
    out, nearest = {}, {}
    for d in SEM_WINDOWS:
        titles = sorted({tm.clean_title(e) for e in _window(events, cutoff, d)})
        M = np.array([vec[x] for x in titles]) if titles else None
        for name, A in axes.items():
            if M is None:
                out[f"sem_w{d}_{name}"] = None
                continue
            sims = (M @ A.T).max(axis=1)
            out[f"sem_w{d}_{name}"] = float(sims.max())
            if with_nearest and d == max(SEM_WINDOWS):
                j = int(sims.argmax())
                nearest[name] = dict(title=titles[j], similarity=round(float(sims[j]), 3))
    return out, nearest


def activity_columns(events, cutoff):
    """How many announcements, nothing about their meaning. Control for the semantic columns: the maximum similarity grows with the title count."""
    return {f"act_w{d}_n": len(_window(events, cutoff, d)) for d in SEM_WINDOWS}


def threshold_review(use, evs, vec, axes, seed=42, per_band=20):
    """Per similarity threshold: how often a sample has at least one close announcement (positives vs controls), and a random
    sample of control matches in the doubtful band (.60-.70) and above it, for reading by eye. Titles stay local."""
    rng = np.random.default_rng(seed)
    names = list(axes)
    rate = {t: dict(pos=[], ctl=[], n_close_pos=[], n_close_ctl=[]) for t in THRESHOLDS}
    pool = {"band_60_70": [], "from_70": []}
    for r in use:
        ev = evs[(r["ticker"], r["target_quarter"])]
        cut = dt.datetime.fromisoformat(r["cutoff"])
        seen, rows = set(), []
        for e in sorted(_window(ev, cut, max(SEM_WINDOWS)), key=tm.t.timestamp, reverse=True):
            k = tm.clean_title(e)
            if k not in seen:
                seen.add(k)
                rows.append((k, e))
        who = "pos" if r["y"] else "ctl"
        if not rows:
            for t in THRESHOLDS:
                rate[t][who].append(0.0)
                rate[t]["n_close_" + who].append(0)
            continue
        best, arg, _ = best_axis(np.array([vec[k] for k, _ in rows]), axes)
        for t in THRESHOLDS:
            n = int((best >= t).sum())
            rate[t][who].append(float(n > 0))
            rate[t]["n_close_" + who].append(n)
        if not r["y"]:
            for i, (k, e) in enumerate(rows):
                item = dict(ticker=r["ticker"], quarter=r["target_quarter"], axis=names[int(arg[i])], similarity=round(float(best[i]), 3), title=e["title"])
                if 0.60 <= best[i] < 0.70:
                    pool["band_60_70"].append(item)
                elif best[i] >= 0.70:
                    pool["from_70"].append(item)
    mean = lambda v: round(float(np.mean(v)), 3) if len(v) else None
    out = {f">={t:.2f}": dict(share_with_a_close_title_positives=mean(v["pos"]), share_with_a_close_title_controls=mean(v["ctl"]),
                            mean_close_titles_positives=mean(v["n_close_pos"]), mean_close_titles_controls=mean(v["n_close_ctl"]))
           for t, v in rate.items()}
    pick = lambda xs: [xs[i] for i in sorted(rng.choice(len(xs), size=min(per_band, len(xs)), replace=False))] if xs else []
    return dict(by_threshold=out, control_matches_to_read={k: pick(v) for k, v in pool.items()})


def run(fresh: Path, encoder_name: str, months=24, body_cap=15, cache: Path | None = None, n_boot=500, n_perm=500, seed=42):
    cohort, events, status = tm.load_fresh(fresh)
    rows, evs = [], {}
    for s in cohort:
        row, ev = tm.sample_row(s, events, {}, status, months, ("mops",), None, body_cap)
        rows.append(row)
        evs[(s["ticker"], s["target_quarter"])] = ev
    use = [r for r in rows if r["eligible"]]
    groups_all = np.array([r["industry"] or r["ticker"] for r in use])
    ok = {g for g in set(groups_all) if {r["y"] for r, gg in zip(use, groups_all) if gg == g} == {0, 1}}
    use = [r for r, g in zip(use, groups_all) if g in ok]
    if len(ok) < 3:
        raise SystemExit(f"need >=3 industries with a positive and a control, found {len(ok)}")
    encode = load_encoder(encoder_name)
    all_titles = [tm.clean_title(e) for r in use for e in evs[(r["ticker"], r["target_quarter"])]]
    anchors_flat = [p for ps in ANCHORS.values() for p in ps]
    vec = embed(all_titles + anchors_flat, encode, cache)
    axes = {k: np.array([vec[p] for p in ps]) for k, ps in ANCHORS.items()}
    nearest = {}
    for r in use:
        ev = evs[(r["ticker"], r["target_quarter"])]
        cutoff = dt.datetime.fromisoformat(r["cutoff"])
        r.update(tone_columns(ev, cutoff))
        r.update(activity_columns(ev, cutoff))
        sem, near = semantic_columns(ev, cutoff, vec, axes, with_nearest=bool(r["y"]))
        r.update(sem)
        if r["y"]:
            nearest[f"{r['ticker']}_{r['target_quarter']}"] = near
    base = tm.feature_columns(use[0])["txt"]
    tone = [c for c in use[0] if c.startswith("tone_w")]
    sem = [c for c in use[0] if c.startswith("sem_w")]
    act = [c for c in use[0] if c.startswith("act_w")]
    arms = {"baseline": base, "+tone6": base + tone, "+semantic": base + sem, "+tone6+semantic": base + tone + sem,
            "tone6 only": tone, "semantic only": sem, "activity only": act}
    docs = [" ".join(tm.clean_title(e) for e in evs[(r["ticker"], r["target_quarter"])]) for r in use]
    y = np.array([r["y"] for r in use])
    groups = np.array([r["industry"] or r["ticker"] for r in use])
    results = {}
    for name, cols in arms.items():
        spec = dict(ex.HEADLINE, cluster=name.startswith(("baseline", "+")))
        oof = ex.oof_scores(spec, cols, use, docs)
        good = np.isfinite(oof)
        rep = tm.fold_report(y[good], oof[good], groups[good], seed, n_boot, n_perm)
        results[name] = dict(n_columns=len(cols), macro_roc_auc=rep.get("macro_roc_auc"), ci95=rep.get("macro_roc_auc_ci95"),
                             permutation_p=rep.get("permutation_p_value"), macro_pr_auc=rep.get("macro_pr_auc"),
                             best_positive_rank_per_industry={f["group"]: f["best_positive_rank"] for f in rep.get("folds", [])})
        a = results[name]
        print(f"{name:18s} cols={a['n_columns']:3d}  macro AUC {a['macro_roc_auc']:.3f}  CI {a['ci95']}  perm p {a['permutation_p']}",
              file=sys.stderr, flush=True)
    return dict(encoder=encoder_name, samples=len(use), positives=int(y.sum()), industries=sorted(ok),
                imbalance="class_weight only (SMOTE not used)", validation="leave-one-industry-out, scored inside each industry fold",
                anchors=ANCHORS, arms=results, threshold_review=threshold_review(use, evs, vec, axes), nearest_titles_of_positives=nearest,
                note="Differences between arms are within the confidence intervals unless the CIs separate; 7 positives cannot prove more.")


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--fresh", required=True)
    a.add_argument("--encoder", default="BAAI/bge-small-zh-v1.5")
    a.add_argument("--out", default="data/semantic_ablation.json")
    a.add_argument("--cache", default="data/title_embeddings.npz")
    a.add_argument("--months", type=int, default=24)
    a.add_argument("--n-boot", type=int, default=500)
    a.add_argument("--n-perm", type=int, default=500)
    x = a.parse_args()
    res = run(Path(x.fresh), x.encoder, x.months, cache=Path(x.cache) if x.encoder != "hash" else None, n_boot=x.n_boot, n_perm=x.n_perm)
    Path(x.out).parent.mkdir(parents=True, exist_ok=True)
    Path(x.out).write_text(json.dumps(res, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    print("\nthreshold review (share of samples with at least one close title / mean number of close titles):", file=sys.stderr)
    for k, v in res["threshold_review"]["by_threshold"].items():
        print(f"  {k}  positives {v['share_with_a_close_title_positives']} / {v['mean_close_titles_positives']}   "
              f"controls {v['share_with_a_close_title_controls']} / {v['mean_close_titles_controls']}", file=sys.stderr)
    print(f"wrote {x.out}  (control_matches_to_read in the file lists titles to read by eye)", file=sys.stderr)


if __name__ == "__main__":
    from scripts.semantic_ablation import main as _main
    _main()
