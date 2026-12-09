import csv, sys

import pytest

from scripts import combine_scores as cs


def test_average_is_the_mean_of_the_two_industry_ranks():
    # p1: riskiest for model 1 (rank pct 1.0), least risky for model 2 (rank pct 0.2) -> 0.6
    mine = {"p1": ("A", 1, .9), "a": ("A", 0, .1), "b": ("A", 0, .2), "c": ("A", 0, .3), "d": ("A", 0, .4)}
    other = {"p1": (1, .0), "a": (0, .9), "b": (0, .8), "c": (0, .7), "d": (0, .6)}
    common, ra, rb, rc = cs.combine(mine, other)
    assert cs.positive_ranks(common, ra) == {"p1": "1/5"} and cs.positive_ranks(common, rb) == {"p1": "5/5"}
    assert abs(rc[common.index("p1")][2] - 0.6) < 1e-9


def test_label_disagreement_stops():
    with pytest.raises(SystemExit):
        cs.combine({"x": ("A", 1, .5)}, {"x": (0, .5)})


def test_cli(tmp_path, monkeypatch, capsys):
    import random
    random.seed(2)
    with open(tmp_path / "m.csv", "w", newline="", encoding="utf-8") as f, open(tmp_path / "o.csv", "w", newline="", encoding="utf-8") as g:
        w = csv.writer(f); w.writerow(["feature_set", "model", "ticker", "target_quarter", "industry", "y", "score"])
        v = csv.writer(g); v.writerow(["ticker", "y", "score"])
        for i in range(40):
            y = 1 if i % 20 == 0 else 0
            w.writerow(["text_event_cluster", "xgboost", i, "2020Q4", "AB"[i // 20], y, random.random() + .5 * y])
            v.writerow([i, y, random.random() + .5 * y])
    monkeypatch.setattr(sys, "argv", ["x", "--mine", str(tmp_path / "m.csv"), "--other", str(tmp_path / "o.csv"), "--out", str(tmp_path / "o")])
    cs.main()
    assert "average" in capsys.readouterr().out and (tmp_path / "o" / "combine_report.json").exists()
