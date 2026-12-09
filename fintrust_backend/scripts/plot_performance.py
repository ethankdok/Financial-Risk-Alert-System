"""ROC figures + threshold metrics for the slide, from the out-of-fold predictions written by scripts.temporal_mining.

Run from fintrust_backend:
    python -m scripts.plot_performance --run data/mining_run5 --out data/figures

Reads <run>/predictions.csv (all companies, headline features) and <run>/predictions_body_subset.csv (body subset).
Every score is leave-one-industry-out, so the curves show companies and industries the model never saw.

How the numbers are built (printed on each figure so nobody has to guess):
  * ROC curve: scores are turned into a rank inside each industry (1 = highest risk) and pooled, because raw scores from
    different industry folds are not on one scale. AUC in the legend is that pooled-rank AUC.
  * Accuracy / precision / recall / F1: the rule is "flag the top K% of companies in every industry" (default K=20). This is
    a ranking rule, not a probability cut-off. With ~1.4% positives, precision and F1 are low whatever the model does,
    because 20% flagged is far more companies than there are cases; recall and AUC are the numbers that say something.
"""
from __future__ import annotations

import argparse, csv, json
from collections import defaultdict
from pathlib import Path

import numpy as np

PANELS = [  # (file, feature_set, model, title)
    ("predictions.csv", "text_event_cluster", "xgboost", "Headline model (all companies) - XGBoost"),
    ("predictions_body_subset.csv", "body_amounts_related", "random_forest", "Content model (experimental) - Random Forest"),
]


def load(path: Path, feature_set: str, model: str):
    rows = [r for r in csv.DictReader(open(path, encoding="utf-8-sig")) if r["feature_set"] == feature_set and r["model"] == model]
    if not rows:
        raise SystemExit(f"{path.name}: no rows for {feature_set}|{model}")
    return [(r["industry"], int(r["y"]), float(r["score"])) for r in rows]


def rank_in_industry(rows):
    """percentile of risk inside the industry: 1.0 = riskiest company. Ties share the average rank."""
    from scipy.stats import rankdata
    by = defaultdict(list)
    for i, (g, _, s) in enumerate(rows):
        by[g].append(i)
    out = np.zeros(len(rows))
    for idx in by.values():
        r = rankdata([rows[i][2] for i in idx], method="average")
        out[idx] = r / len(idx)
    return out


def metrics(rows, top_pct):
    from sklearn.metrics import roc_auc_score, roc_curve
    y = np.array([r[1] for r in rows])
    pr = rank_in_industry(rows)
    fpr, tpr, _ = roc_curve(y, pr)
    folds = []
    by = defaultdict(list)
    for i, (g, _, _) in enumerate(rows):
        by[g].append(i)
    for g, idx in by.items():
        if len({rows[i][1] for i in idx}) == 2:
            folds.append(roc_auc_score([rows[i][1] for i in idx], [rows[i][2] for i in idx]))
    flag = pr > 1 - top_pct / 100 + 1e-12
    tp, fp = int((flag & (y == 1)).sum()), int((flag & (y == 0)).sum())
    fn, tn = int((~flag & (y == 1)).sum()), int((~flag & (y == 0)).sum())
    prec = tp / (tp + fp) if tp + fp else 0.0
    rec = tp / (tp + fn) if tp + fn else 0.0
    return dict(n=len(y), positives=int(y.sum()), pooled_rank_auc=float(roc_auc_score(y, pr)),
                macro_auc=float(np.mean(folds)), folds=len(folds), top_pct=top_pct, flagged=int(flag.sum()),
                tp=tp, fp=fp, fn=fn, tn=tn, accuracy=(tp + tn) / len(y), precision=prec, recall=rec,
                f1=2 * prec * rec / (prec + rec) if prec + rec else 0.0,
                accuracy_if_nothing_flagged=1 - y.mean()), fpr, tpr


def draw(ax, title, m, fpr, tpr):
    ax.plot(fpr, tpr, color="#3b6fc9", lw=2, drawstyle="steps-post", label=f"ROC curve (AUC = {m['pooled_rank_auc']:.4f})")
    ax.plot([0, 1], [0, 1], "--", color="#999", lw=1, label="Random baseline (AUC = 0.50)")
    ax.set_xlim(0, 1); ax.set_ylim(0, 1.02)
    ax.set_xlabel("False positive rate"); ax.set_ylabel("True positive rate")
    ax.set_title(f"{title}\nROC Curve (leave-one-industry-out)", fontsize=11, fontweight="bold")
    ax.grid(alpha=.25); ax.legend(loc="lower right", fontsize=8)
    ax.text(0.5, -0.30, f"Recall {m['recall']:.4f}   Precision {m['precision']:.4f}   F1 {m['f1']:.4f}   Accuracy {m['accuracy']:.4f}\n"
                        f"rule: flag top {m['top_pct']:g}% of each industry | n={m['n']}, positives={m['positives']}",
            transform=ax.transAxes, ha="center", va="top", fontsize=9)


def main():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--run", required=True, help="mining output folder holding predictions*.csv")
    a.add_argument("--out", default="data/figures")
    a.add_argument("--top-pct", type=float, default=20.0, help="flag the top K%% of every industry for accuracy/precision/recall/F1")
    x = a.parse_args()
    run, out = Path(x.run), Path(x.out)
    out.mkdir(parents=True, exist_ok=True)
    fig, axes = plt.subplots(1, 2, figsize=(12, 5.8))
    report = {}
    for ax, (fname, fs, mdl, title) in zip(axes, PANELS):
        f = run / fname
        if not f.exists():
            ax.axis("off"); ax.set_title(f"{fname} not found"); continue
        m, fpr, tpr = metrics(load(f, fs, mdl), x.top_pct)
        draw(ax, title, m, fpr, tpr)
        report[f"{fs}|{mdl}"] = m
        one, a1 = plt.subplots(figsize=(6, 5.8))
        draw(a1, title, m, fpr, tpr)
        one.tight_layout(); one.savefig(out / f"roc_{fs}_{mdl}.png", dpi=200); plt.close(one)
    fig.tight_layout(); fig.savefig(out / "roc_both.png", dpi=200)
    (out / "performance_metrics.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    for k, m in report.items():
        print(f"{k}: AUC {m['pooled_rank_auc']:.3f} (macro {m['macro_auc']:.3f}, {m['folds']} industries) | top {m['top_pct']:g}% flagged "
              f"{m['flagged']}/{m['n']}: recall {m['recall']:.3f} precision {m['precision']:.3f} F1 {m['f1']:.3f} accuracy {m['accuracy']:.3f}")
    print("saved to", out.resolve())


if __name__ == "__main__":
    main()
