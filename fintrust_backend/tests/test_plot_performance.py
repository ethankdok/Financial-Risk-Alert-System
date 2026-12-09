import csv, sys

from scripts import plot_performance as pp


def _write(path, fs, model, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, ["feature_set", "model", "ticker", "target_quarter", "industry", "y", "score"])
        w.writeheader()
        for i, (g, y, s) in enumerate(rows):
            w.writerow(dict(feature_set=fs, model=model, ticker=str(i), target_quarter="2020Q4", industry=g, y=y, score=s))


def test_metrics_use_ranks_inside_each_industry():
    # industry A scores live on a different scale from B; both cases are still the riskiest of their industry
    rows = [("A", 1, 0.9), ("A", 0, 0.5), ("A", 0, 0.1), ("A", 0, 0.2), ("A", 0, 0.3),
            ("B", 1, 0.02), ("B", 0, 0.01), ("B", 0, 0.005), ("B", 0, 0.004), ("B", 0, 0.001)]
    m, fpr, tpr = pp.metrics(rows, top_pct=20)
    assert m["pooled_rank_auc"] == 1.0 and m["macro_auc"] == 1.0
    assert (m["tp"], m["fp"], m["fn"]) == (2, 0, 0) and m["recall"] == 1.0 and m["f1"] == 1.0
    assert abs(m["accuracy_if_nothing_flagged"] - 0.8) < 1e-9


def test_cli_writes_figures_and_metrics(tmp_path, monkeypatch):
    import random
    random.seed(0)
    rows = [(g, 1 if j == 0 else 0, random.random() + (0.5 if j == 0 else 0)) for g in "ABCDEFG" for j in range(12)]
    _write(tmp_path / "predictions.csv", "text_event_cluster", "xgboost", rows)
    _write(tmp_path / "predictions_body_subset.csv", "body_amounts_related", "random_forest", rows)
    monkeypatch.setattr(sys, "argv", ["x", "--run", str(tmp_path), "--out", str(tmp_path / "fig")])
    pp.main()
    for f in ("roc_both.png", "roc_text_event_cluster_xgboost.png", "roc_body_amounts_related_random_forest.png", "performance_metrics.json"):
        assert (tmp_path / "fig" / f).stat().st_size > 0
