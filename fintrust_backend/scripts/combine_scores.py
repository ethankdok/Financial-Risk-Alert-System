"""Does adding a second model (e.g. the teammate's news model) help? Late fusion of out-of-fold scores.

Run from fintrust_backend:
    python -m scripts.combine_scores --mine data/mining_run5/predictions.csv --other news_oof.csv --out data/figures

--mine   predictions.csv from scripts.temporal_mining (feature_set/model picked with --feature-set/--model)
--other  CSV with columns ticker,y,score (out-of-fold scores of the other model; NOT scores on its own training data)
Both are turned into a rank inside the industry (industry comes from --mine), averaged, and scored on the companies both
models cover. The table shows each model alone and the average on those same companies, so the comparison is fair.
With ~7 positives a difference of a few AUC points is not evidence; look at where each positive ranks.
"""
from __future__ import annotations

import argparse, csv, json
from pathlib import Path

import numpy as np

from scripts import plot_performance as pp


def read_mine(path, feature_set, model):
    return {r["ticker"]: (r["industry"], int(r["y"]), float(r["score"]))
            for r in csv.DictReader(open(path, encoding="utf-8-sig")) if r["feature_set"] == feature_set and r["model"] == model}


def read_other(path):
    return {str(r["ticker"]).strip(): (int(float(r["y"])), float(r["score"])) for r in csv.DictReader(open(path, encoding="utf-8-sig"))}


def combine(mine, other, w_mine=0.5):
    """Rows for companies in both; y must agree. Returns (rows_mine, rows_other, rows_avg) as (industry, y, score)."""
    common = sorted(set(mine) & set(other))
    bad = [t for t in common if mine[t][1] != other[t][0]]
    if bad:
        raise SystemExit(f"labels disagree for {len(bad)} companies, e.g. {bad[:5]}; fix the labels before combining")
    a = [(mine[t][0], mine[t][1], mine[t][2]) for t in common]
    b = [(mine[t][0], mine[t][1], other[t][1]) for t in common]
    ra, rb = pp.rank_in_industry(a), pp.rank_in_industry(b)
    avg = [(g, y, w_mine * x + (1 - w_mine) * z) for (g, y, _), x, z in zip(a, ra, rb)]
    return common, a, b, avg


def positive_ranks(common, rows):
    """best (lowest) rank of each positive inside its industry, 1 = riskiest."""
    out = {}
    for t, (g, y, s) in zip(common, rows):
        if y == 1:
            peers = [r[2] for r in rows if r[0] == g]
            out[t] = f"{1 + sum(p > s for p in peers)}/{len(peers)}"
    return out


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--mine", required=True)
    a.add_argument("--feature-set", default="text_event_cluster")
    a.add_argument("--model", default="xgboost")
    a.add_argument("--other", required=True)
    a.add_argument("--weight-mine", type=float, default=0.5)
    a.add_argument("--top-pct", type=float, default=20.0)
    a.add_argument("--out", default="data/figures")
    x = a.parse_args()
    mine, other = read_mine(x.mine, x.feature_set, x.model), read_other(x.other)
    common, ra, rb, rc = combine(mine, other, x.weight_mine)
    ys = sum(r[1] for r in ra)
    print(f"companies in both: {len(common)} (positives {ys}); mine only {len(set(mine) - set(other))}, other only {len(set(other) - set(mine))}")
    if ys < 2:
        raise SystemExit("fewer than 2 positives in the overlap; nothing to compare")
    rep = {}
    for name, rows in (("mine", ra), ("other", rb), (f"average (w_mine={x.weight_mine})", rc)):
        m, _, _ = pp.metrics(rows, x.top_pct)
        rep[name] = dict(m, positive_ranks=positive_ranks(common, rows))
        print(f"{name:24s} AUC {m['pooled_rank_auc']:.3f} macro {m['macro_auc']:.3f} | top {x.top_pct:g}%: recall {m['recall']:.2f} "
              f"precision {m['precision']:.2f} F1 {m['f1']:.2f} | positive ranks {rep[name]['positive_ranks']}")
    Path(x.out).mkdir(parents=True, exist_ok=True)
    (Path(x.out) / "combine_report.json").write_text(json.dumps(rep, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
