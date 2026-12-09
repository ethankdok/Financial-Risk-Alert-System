import csv, datetime as dt, json

import pytest

from scripts import export_model as ex
from scripts import score_quarter as sq
from scripts import temporal_mining as tm
from tests.test_export_model import _fresh


@pytest.fixture(scope="module")
def exported(tmp_path_factory):
    root = tmp_path_factory.mktemp("sq")
    fresh, out = root / "fresh", root / "out"
    fresh.mkdir()
    _fresh(fresh)
    ex.build(fresh, out)
    cohort, events, status = tm.load_fresh(fresh)
    rows = [tm.sample_row(s, events, {}, status)[0] for s in cohort]  # the research path, default cut-off
    cols = sorted({k for r in rows for k in r})
    with (root / "features.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)
    code = next(r["ticker"] for r in rows if r["y"] == 1)
    return dict(fresh=fresh, out=out, features=root / "features.csv", code=code)


def test_live_code_path_reproduces_the_training_row_and_final_model_score(exported):
    res = sq.parity_check(exported["fresh"], exported["out"], exported["code"], "2020Q4", exported["features"])
    assert res["ok"], res
    assert res["features_checked"] > 50 and not res["features_mismatched"]
    assert all(v["identical"] for v in res["scores"].values())


def test_record_shape_and_historical_mode(exported):
    rec, = sq.score_live(exported["fresh"], exported["out"], [exported["code"]], "2020Q4")
    assert {"analysis_mode", "cutoff", "generated_at", "preliminary", "seen_in_training", "n_events", "headline", "content", "evidence"} <= set(rec)
    assert rec["analysis_mode"] == "historical_backtest" and rec["preliminary"] is False and rec["seen_in_training"] is True
    assert rec["cutoff"].endswith("+08:00") and rec["generated_at"].endswith("+08:00") and rec["eligible"] is True
    for key in ("headline", "content"):
        m = rec[key]
        assert 0 <= m["index"] <= 100 and m["level"] in ("low", "medium", "elevated", "high") and isinstance(m["drivers"], list)
    assert rec["n_events"] == len(rec["evidence"]) > 0
    e = rec["evidence"][0]
    assert {"title", "published_at", "source_url", "event_type", "topics"} <= set(e) and "text" not in e and "body_text" not in e


def test_as_of_before_the_research_cutoff_is_preliminary_and_uses_fewer_events(exported):
    full, = sq.score_live(exported["fresh"], exported["out"], [exported["code"]], "2020Q4")
    early, = sq.score_live(exported["fresh"], exported["out"], [exported["code"]], "2020Q4", dt.date(2020, 6, 1))
    assert early["preliminary"] is True and early["as_of"] == "2020-06-01" and early["cutoff"].startswith("2020-06-01T23:59:59")
    assert early["n_events"] < full["n_events"]
    assert max(e["published_at"] for e in early["evidence"]) <= early["cutoff"]


def test_company_without_a_complete_download_gets_no_score_and_a_reason(exported):
    rec, = sq.score_live(exported["fresh"], exported["out"], ["9999"], "2020Q4")
    assert rec["eligible"] is False and rec["headline"] is None and rec["content"] is None and rec["reason"]
    assert rec["seen_in_training"] is False and rec["evidence"] == []


def test_mode_and_cutoff_rules():
    assert sq.mode_of("2027Q1", "2026-12-10") == "prospective"
    assert sq.mode_of("2027Q1", "2027-02-01") == "prospective"  # quarter running, outcome unknown
    assert sq.mode_of("2021Q4", "2026-12-10") == "historical_backtest"
    today = dt.datetime.now(tm.TZ)
    cut, pre = sq.cutoff_for("2099Q1", today.date())  # a quarter far ahead: information up to this very moment
    assert pre and cut <= dt.datetime.now(tm.TZ) and cut.date() == today.date()
    cut, pre = sq.cutoff_for("2099Q1", dt.date(2099, 6, 1))  # a date in the future cannot be used: clamped to now
    assert pre and cut <= dt.datetime.now(tm.TZ)
    cut, pre = sq.cutoff_for("2019Q4", dt.date(2026, 1, 1))  # the quarter's research cut-off has long passed
    assert not pre and cut.date() == dt.date(2019, 9, 30)
    assert sq.cutoff_for("2019Q4", None) == (cut, False)


def test_save_writes_forecast_file_and_never_touches_the_backtest(exported):
    before = (exported["out"] / "risk_scores.json").read_bytes()
    rec, = sq.score_live(exported["fresh"], exported["out"], [exported["code"]], "2020Q4")
    f = sq.save(exported["out"], [rec], "2020Q4")
    f = sq.save(exported["out"], [rec], "2020Q4")  # idempotent
    assert f.name == "forecast_scores.json" and (exported["out"] / "risk_scores.json").read_bytes() == before
    doc = json.loads(f.read_text(encoding="utf-8"))
    assert len(doc["scores"]) == 1 and "not a probability" in doc["index_basis"]
