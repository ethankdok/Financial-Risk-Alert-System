import datetime as dt

import numpy as np
import pytest

from scripts import score_quarter as sq
from scripts import semantic_signals as ss
from scripts import temporal_mining as tm
from tests.test_score_quarter import exported  # noqa: F401  (fixture)

CUT = dt.datetime(2021, 1, 1, 23, 59, tzinfo=tm.TZ)


class Lookup:
    """Encoder with chosen unit vectors: the first anchor of an axis, a blend, or something unrelated, so closeness is exact."""
    def __init__(self, table, dim=16):
        self.table, self.dim = table, dim

    def __call__(self, texts):
        out = []
        for t in texts:
            v = np.zeros(self.dim)
            v[self.table.get(t, 15)] = 1.0
            out.append(v)
        return np.array(out)


def ev(title, day, url="https://mops.example/x"):
    d = CUT - dt.timedelta(days=day)
    return dict(title=title, published_at=d.isoformat(), announced_at=d.isoformat(), source_url=url, category="x", topics=[])


def engine():
    flat = [p for ps in ss.ANCHORS.values() for p in ps]
    table = {p: i % 14 for i, p in enumerate(flat)}
    return ss.Engine(Lookup(table), "lookup"), table, flat


def test_events_are_assigned_to_their_closest_concept_and_listed_once():
    eng, table, flat = engine()
    corr = ss.ANCHORS["filing_correction"][0]
    ev_corr = ev(corr, 30)
    ev_other = ev("董事會決議召開股東會", 10)  # not close to any concept
    rec = ss.signals([ev_corr, ev_other], CUT, eng)
    assert rec["model"] == "lookup" and rec["threshold"] == ss.THRESHOLD and rec["n_titles"] == 2
    by = {a["axis"]: a for a in rec["axes"]}
    assert list(by) == list(ss.ANCHORS) and all({"label_zh", "label_en", "n_close", "matches"} <= set(a) for a in rec["axes"])
    m = by["filing_correction"]["matches"]
    assert len(m) == 1 and m[0]["title"] == corr and m[0]["similarity"] == pytest.approx(1.0) and m[0]["source_url"]
    assert by["filing_correction"]["similarity_90"] == pytest.approx(1.0)
    assert sum(a["n_close"] for a in rec["axes"]) == 1  # one announcement, listed under one concept only
    assert all(not a["matches"] for n, a in by.items() if n != "filing_correction")


def test_windows_and_cutoff_are_respected():
    eng, *_ = engine()
    t = ss.ANCHORS["auditor_control"][0]
    old = ss.signals([ev(t, 200)], CUT, eng)  # older than 90 days: only the 365-day window sees it
    a = next(x for x in old["axes"] if x["axis"] == "auditor_control")
    assert a["similarity_90"] is None and a["similarity_365"] == pytest.approx(1.0) and len(a["matches"]) == 1
    future = ss.signals([ev(t, -5), ev(t, 400)], CUT, eng)  # after the cut-off or older than a year: not used
    assert future["n_titles"] == 0 and all(not x["matches"] and x["similarity_365"] is None for x in future["axes"])


def test_repeated_titles_keep_the_newest_and_only_the_top_few_are_listed():
    eng, table, flat = engine()
    t = ss.ANCHORS["funding_pressure"][0]
    rec = ss.signals([ev(t, 50, "old"), ev(t, 5, "new")], CUT, eng)
    a = next(x for x in rec["axes"] if x["axis"] == "funding_pressure")
    assert [m["source_url"] for m in a["matches"]] == ["new"]
    many = [ev(p, i + 1) for i, p in enumerate(ss.ANCHORS["funding_pressure"] + ss.ANCHORS["related_party"])]
    rec = ss.signals(many, CUT, eng, top=2)
    assert all(len(x["matches"]) <= 2 for x in rec["axes"])
    assert next(x for x in rec["axes"] if x["axis"] == "funding_pressure")["n_close"] == len(ss.ANCHORS["funding_pressure"])


def test_no_body_text_and_original_title_are_returned():
    eng, *_ = engine()
    t = ss.ANCHORS["clarification"][0]
    e = ev(t, 3)
    e["body_text"] = "SECRET BODY"
    rec = ss.signals([e], CUT, eng)
    assert "SECRET BODY" not in repr(rec)
    e2 = ev("更正財務報告 第2季 1,234 千元", 3)  # numbers are cleaned for matching only, the shown title is the original
    rec = ss.signals([e2], CUT, ss.Engine(ss.HashEncoder(), "hash"), threshold=-1.0)
    shown = [m["title"] for a in rec["axes"] for m in a["matches"]]
    assert shown == [e2["title"]]


def test_score_live_adds_semantic_only_when_asked(exported):  # noqa: F811
    off, = sq.score_live(exported["fresh"], exported["out"], [exported["code"]], "2020Q4")
    assert "semantic" not in off
    never, = sq.score_live(exported["fresh"], exported["out"], [exported["code"]], "2020Q4", semantic=False)
    assert "semantic" not in never
    on, = sq.score_live(exported["fresh"], exported["out"], [exported["code"]], "2020Q4", semantic=ss.Engine(ss.HashEncoder(), "hash"))
    assert on["semantic"]["model"] == "hash" and len(on["semantic"]["axes"]) == len(ss.ANCHORS)
    assert on["headline"]["score"] == off["headline"]["score"]  # explanation layer: the score does not move
    assert "text" not in repr(on["semantic"]) and on["semantic"]["note"]
    unscored, = sq.score_live(exported["fresh"], exported["out"], ["9999"], "2020Q4", semantic=ss.Engine(ss.HashEncoder(), "hash"))
    assert "semantic" not in unscored


def test_env_switch_and_failed_encoder_degrade_to_null(exported, monkeypatch):  # noqa: F811
    ss.reset_default_engine()
    monkeypatch.setenv("FINTRUST_SEMANTIC", "1")
    monkeypatch.setattr(ss, "load_fastembed", lambda model: (_ for _ in ()).throw(ImportError("no fastembed")))
    rec, = sq.score_live(exported["fresh"], exported["out"], [exported["code"]], "2020Q4")
    assert rec["semantic"] is None and rec["headline"]["index"] is not None  # the forecast itself is unaffected
    monkeypatch.setenv("FINTRUST_SEMANTIC", "0")
    assert ss.default_engine() is None
    ss.reset_default_engine()


def test_stored_record_without_semantic_is_scored_again_only_when_the_layer_is_on(exported, tmp_path, monkeypatch):  # noqa: F811
    store = sq.FileStore(tmp_path)
    rec, = sq.score_live(exported["fresh"], exported["out"], [exported["code"]], "2020Q4")
    store.put(rec)
    calls = []
    fetcher = lambda *a, **k: calls.append(1)
    ss.reset_default_engine()
    monkeypatch.setenv("FINTRUST_SEMANTIC", "0")
    sq.score_company(exported["code"], "2020Q4", exported["fresh"], exported["out"], store=store, fetcher=fetcher, delay=0)
    assert not calls  # layer off: the stored record is served
    monkeypatch.setenv("FINTRUST_SEMANTIC", "1")
    monkeypatch.setattr(ss, "load_fastembed", lambda model: ss.HashEncoder())
    rec2, from_store = sq.score_company(exported["code"], "2020Q4", exported["fresh"], exported["out"], store=store, fetcher=fetcher, delay=0)
    assert calls and not from_store and rec2["semantic"]["model"] == ss.MODEL
    ss.reset_default_engine()
