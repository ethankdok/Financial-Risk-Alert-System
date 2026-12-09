"""Synthetic fixtures only: these check rules and plumbing, never produce research results."""
import random
from datetime import datetime, timedelta

import numpy as np

from app.services import temporal_research_pipeline as p
from scripts import temporal_mining as m
from scripts.temporal_backfill import quarter_cutoff


def ev(code, day, title, source="mops"):
    return m.to_event(source, code, title, "", p.published(day, "09:00:00"), "https://mops.twse.com.tw/x")


def test_filing_deadlines_and_lookahead():
    cut = quarter_cutoff("2021Q4")  # 2021-09-30 23:59:59.999999
    assert m.filing_deadline("2021Q2").isoformat() == "2021-08-14"
    assert m.usable_period("2021Q2", cut)
    assert not m.usable_period("2021Q3", cut)       # due 2021-11-14: look-ahead
    assert m.filing_deadline("2020Q4").isoformat() == "2021-03-31"
    assert m.usable_period("2020Q4", cut)
    assert not m.usable_period("2020Q4", quarter_cutoff("2021Q1"))  # cutoff 2020-12-31 -> not yet


def test_events_after_cutoff_and_before_window_are_dropped():
    cut = quarter_cutoff("2021Q4")
    events = [ev("8084", "2021-09-30", "更正營收"), ev("8084", "2021-10-01", "更正之後"), ev("8084", "2019-09-30", "太早")]
    kept = m.window_events(events, cut, 24)
    assert [e["title"] for e in kept] == ["更正營收"]


def test_financial_asof_uses_only_filed_quarters_and_keeps_nan():
    rows = [dict(code="8084", period="2021Q2", M_Score="-2.0", F_Score="1"), dict(code="8084", period="2021Q3", M_Score="9", F_Score="9")]
    out = m.financial_asof(rows, quarter_cutoff("2021Q4"))
    assert out["fin_period"] == "2021Q2" and out["fin_M_Score"] == -2.0
    assert np.isnan(out["fin_DSRI"])  # missing stays NaN, never 0


def test_clustering_blocks_on_tiny_corpus():
    res, labels = m.cluster_report(["a", "b"])
    assert "blocked" in res and labels is None


def test_supervised_blocked_when_coverage_incomplete():
    rows = [dict(ticker="1", target_quarter="2021Q4", y=1, industry="A", eligible=False)]
    assert "blocked" in m.evaluate(rows, {})


def test_supervised_path_runs_on_synthetic_data(tmp_path):
    random.seed(1)
    words = ["更正", "訂單", "增資", "法說會", "股利", "子公司", "營收", "存貨"]
    cohort, events, status = [], {}, {}
    n = 0
    for ind in "ABCD":
        for k in range(5):
            n += 1
            code = f"{1000 + n}"
            y = int(k == 0)
            cohort.append(dict(ticker=code, target_quarter="2021Q4", y=str(y), industry=ind))
            for y_ in (2019, 2020, 2021):
                status[f"mops:{code}:{y_}"] = "parsed_unreconciled"
            events[code] = [ev(code, (datetime(2020, 1, 1) + timedelta(days=random.randint(0, 600))).date().isoformat(),
                               random.choice(words) + random.choice(words) + ("虧損" if y else "")) for _ in range(30)]
    report = m.run(cohort, events, status, {}, tmp_path)
    assert report["eligible_samples"] == 20
    res = report["supervised"]["results"]
    assert "text_event|logreg_l2" in res and "text_event_cluster|random_forest" in res
    assert 0 <= res["text_event|logreg_l2"]["roc_auc"] <= 1
    assert (tmp_path / "samples_features.csv").exists() and (tmp_path / "panel_monthly.csv").exists()


def test_snapshot_only_sources_rejected_and_other_sources_ignored(tmp_path):
    import pytest
    cohort = [dict(ticker="8084", target_quarter="2021Q4", y="1", industry="")]
    events = {"8084": [ev("8084", "2021-05-01", "更正營收"), ev("8084", "2021-05-02", "媒體報導", source="cna_rss")]}
    with pytest.raises(ValueError):
        m.run(cohort, events, {}, {}, tmp_path, 24, ("mops", "cna_rss"))
    rep = m.run(cohort, events, {}, {}, tmp_path, 24, ("mops",))
    assert rep["unused_sources"] == ["cna_rss"]
    row = m.sample_row(cohort[0], events, {}, {}, 24, ("mops",))[0]
    assert row["n_events"] == 1 and row["src_cna_rss_events"] == 1 and row["src_mops_events"] == 1


def test_gdelt_columns_added_without_changing_eligibility():
    from scripts import gdelt_features as g
    s = dict(ticker="8084", target_quarter="2021Q4", y="1", industry="29")
    events = {"8084": [ev("8084", "2021-08-01", "更正營收")]}
    status = {f"mops:8084:{y}": "parsed_unreconciled" for y in (2019, 2020, 2021)}
    gd = {"8084": [dict(ts=datetime.fromisoformat("2021-09-01T00:00:00+08:00"), domain="a.com", tone=-3.0, pos=1.0, neg=4.0, polarity=5.0)]}
    base, _ = m.sample_row(s, events, {}, status)
    with_gd, _ = m.sample_row(s, events, {}, status, gdelt=gd)
    assert with_gd["gd_w90_n"] == 1 and with_gd["eligible"] == base["eligible"] and "gd_w90_n" not in base


def test_load_fresh_attaches_detail_body_only_where_fetched(tmp_path):
    import csv as _csv, json as _json
    (tmp_path / "events" / "1806").mkdir(parents=True)
    (tmp_path / "details" / "1806").mkdir(parents=True)
    (tmp_path / "cohort.csv").write_text("ticker,target_quarter,y,industry\n1806,2020Q3,1,X\n", encoding="utf-8")
    btn = "seq_no.value='1';spoke_time.value='152843';spoke_date.value='20190108';co_id.value='1806'"
    rows = [dict(title="資金貸與", published_at="2019-01-08T15:28:43+08:00", raw_row=btn, source_url=""),
            dict(title="其他公告", published_at="2019-02-01T09:00:00+08:00", raw_row="<tr></tr>", source_url="")]
    (tmp_path / "events" / "1806" / "2019.json").write_text(_json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    (tmp_path / "details" / "1806" / "x.json").write_text(_json.dumps(dict(spoke_date="20190108", spoke_time="152843", seq_no="1", text="貸與金額一億元")), encoding="utf-8")
    _, events, _ = m.load_fresh(tmp_path)
    by = {e["title"]: e["body_text"] for e in events["1806"]}
    assert "貸與金額" in by["資金貸與"] and by["其他公告"] == ""
    assert all(e["text"] == "" for e in events["1806"])  # headline pipeline never sees bodies


def test_company_with_no_mops_history_is_excluded_with_a_reason_not_treated_as_quiet():
    s = dict(ticker="2358", target_quarter="2022Q4", y="1", industry="X")
    status = {f"mops:2358:{y}": "source_not_public_issuer" for y in (2020, 2021, 2022)}
    row, _ = m.sample_row(s, {}, {}, status)
    assert row["eligible"] is False and row["coverage_blockers"] == "source_not_public_issuer"


def test_fold_report_scores_each_industry_alone():
    import numpy as np
    from scripts.temporal_mining import fold_report
    # two industries; scores live on different scales, which is what broke pooling
    y = np.array([1, 0, 0, 0, 1, 0, 0, 0])
    g = np.array(["a"] * 4 + ["b"] * 4)
    good = np.array([.9, .1, .2, .3, 90, 10, 20, 30.0])
    rep = fold_report(y, good, g, n_boot=200, n_perm=200)
    assert rep["n_folds"] == 2 and rep["macro_roc_auc"] == 1.0 and rep["pooled_rank_roc_auc"] == 1.0
    flat = fold_report(y, np.zeros(8), g, n_boot=200, n_perm=200)
    assert flat["macro_roc_auc"] == 0.5 and flat["pooled_rank_roc_auc"] == 0.5
    assert rep["permutation_p_value"] < flat["permutation_p_value"]


def test_fast_auc_equals_sklearn_including_ties():
    from sklearn.metrics import roc_auc_score
    rng = np.random.default_rng(0)
    for _ in range(20):
        y = np.r_[np.ones(3, int), np.zeros(9, int)]
        s = rng.integers(0, 5, 12).astype(float)  # many ties
        assert abs(m._auc(y, s) - roc_auc_score(y, s)) < 1e-12

