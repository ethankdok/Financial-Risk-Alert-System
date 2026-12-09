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
    for key in ("headline", "content"):
        feats = rec[key]["features"]
        assert len(feats) > 10 and len({f["feature"] for f in feats}) == len(feats)
        assert all({"feature", "value", "typical", "push", "importance"} <= set(f) for f in feats)
        by = {f["feature"]: f for f in feats}
        for d in rec[key]["drivers"]:  # the short list is a subset of the full table, with the same push
            assert by[d["feature"]]["push"] == d["push"] and by[d["feature"]]["value"] == d["value"]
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


def _stub_fetch(calls):
    def fetcher(fresh, tickers, target, months, delay):
        calls.append(list(tickers))
    return fetcher


def test_score_company_downloads_scores_stores_then_serves_from_the_store(exported, tmp_path):
    import shutil
    out = tmp_path / "out"
    shutil.copytree(exported["out"], out, ignore=shutil.ignore_patterns("forecast_scores.json*"))
    calls, stages = [], []
    rec, stored = sq.score_company(exported["code"], "2020Q4", exported["fresh"], out, fetcher=_stub_fetch(calls), on_stage=stages.append)
    assert stored is False and calls == [[exported["code"]]] and stages == ["fetching", "scoring", "saving"]
    assert rec["headline"]["index"] >= 0 and any(r["ticker"] == exported["code"] for r in json.loads((out / "forecast_scores.json").read_text(encoding="utf-8"))["scores"])
    stages.clear()
    again, stored = sq.score_company(exported["code"], "2020Q4", exported["fresh"], out, fetcher=_stub_fetch(calls), on_stage=stages.append)
    assert stored is True and stages == ["cached"] and len(calls) == 1 and again["generated_at"] == rec["generated_at"]


def test_stale_record_is_scored_again(exported, tmp_path):
    import shutil
    out = tmp_path / "out"
    shutil.copytree(exported["out"], out, ignore=shutil.ignore_patterns("forecast_scores.json*"))
    calls = []
    sq.score_company(exported["code"], "2020Q4", exported["fresh"], out, fetcher=_stub_fetch(calls))
    sq.score_company(exported["code"], "2020Q4", exported["fresh"], out, max_age_hours=0.0, fetcher=_stub_fetch(calls))
    assert len(calls) == 2


def test_failed_download_raises_and_stores_nothing(exported, tmp_path):
    import shutil
    out = tmp_path / "out"
    shutil.copytree(exported["out"], out, ignore=shutil.ignore_patterns("forecast_scores.json*"))

    def broken(*a):
        raise OSError("403")
    with pytest.raises(sq.LiveScoreError):
        sq.score_company("9999", "2020Q4", exported["fresh"], out, fetcher=broken)
    assert not (out / "forecast_scores.json").exists()
    for bad in ("12", "abcd", "../1"):
        with pytest.raises(ValueError):
            sq.score_company(bad, "2020Q4", exported["fresh"], out, fetcher=broken)


def test_ticker_filter_in_load_fresh_matches_the_full_load(exported):
    _, all_events, _ = tm.load_fresh(exported["fresh"])
    _, one, _ = tm.load_fresh(exported["fresh"], {exported["code"]})
    assert set(one) == {exported["code"]} and one[exported["code"]] == all_events[exported["code"]]
