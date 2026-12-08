"""Synthetic fixtures only: rules and plumbing, never research results."""
import json
from datetime import datetime

import numpy as np

from scripts import gdelt_features as g
from scripts.temporal_backfill import quarter_cutoff


def row(day, tone, url, domain="a.com", ticker="8084"):
    return dict(ticker=ticker, first_seen_at=f"{day}T03:00:00+00:00", source_url=url, domain=domain,
                tone=f"{tone},1.0,{1.0 - tone},{2.0},10,1,300", source="GDELT GKG")


def write(tmp_path, rows):
    (tmp_path / "gdelt_news_candidates.jsonl").write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")


def test_missing_file_is_empty_not_error(tmp_path):
    assert g.load_gdelt(tmp_path) == {}


def test_duplicate_alias_matches_are_one_article_and_bad_tone_skipped(tmp_path):
    write(tmp_path, [row("2021-09-01", -2, "u1"), row("2021-09-01", -2, "u1"), dict(row("2021-09-02", 1, "u2"), tone="oops")])
    assert len(g.load_gdelt(tmp_path)["8084"]) == 1


def test_asof_drops_after_cutoff_and_before_window(tmp_path):
    cut = quarter_cutoff("2021Q4")  # 2021-09-30
    write(tmp_path, [row("2021-09-20", -4, "a"), row("2021-10-05", -9, "after"), row("2019-01-01", -9, "old"), row("2021-06-01", 2, "b", "b.com")])
    out = g.gdelt_asof(g.load_gdelt(tmp_path)["8084"], cut, 24)
    assert out["gd_total_n"] == 2 and out["gd_w365_n"] == 2 and out["gd_w30_n"] == 1
    assert out["gd_w365_domains"] == 2 and out["gd_w365_neg_share"] == 0.5
    assert out["gd_w365_mean_tone"] == -1.0           # (-4 + 2) / 2, the post-cutoff -9 never enters


def test_no_articles_gives_zero_count_but_nan_tone():
    out = g.gdelt_asof([], quarter_cutoff("2021Q4"), 24)
    assert out["gd_w90_n"] == 0 and np.isnan(out["gd_w90_mean_tone"])   # "not observed" must not become tone 0
