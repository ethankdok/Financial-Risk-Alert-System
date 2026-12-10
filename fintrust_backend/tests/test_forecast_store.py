"""Forecast record stores (file / Firestore with an in-memory fake client) and the live-job budget."""
import datetime as dt
import json

import pytest

from scripts import forecast_store as fs
from scripts import score_quarter as sq
from tests.test_score_quarter import exported, _stub_fetch  # noqa: F401  (fixture reuse)


class FakeSnap:
    def __init__(self, data): self._d = data; self.exists = data is not None
    def to_dict(self): return json.loads(json.dumps(self._d)) if self._d is not None else None


class FakeDoc:
    def __init__(self, coll, key): self.coll, self.key = coll, key
    def get(self): return FakeSnap(self.coll.docs.get(self.key))
    def set(self, data): self.coll.docs[self.key] = json.loads(json.dumps(data))


class FakeColl:
    def __init__(self): self.docs = {}
    def document(self, key): return FakeDoc(self, key)
    def where(self, field, op, value):
        assert op == "=="
        out = FakeColl(); out.docs = {k: v for k, v in self.docs.items() if v.get(field) == value}
        return out
    def stream(self): return [FakeSnap(v) for v in self.docs.values()]


class FakeClient:
    def __init__(self): self.colls = {}
    def collection(self, name): return self.colls.setdefault(name, FakeColl())


def rec(tk="9001", target="2027Q1", made=None, **kw):
    return dict(ticker=tk, target_quarter=target, analysis_mode="prospective", generated_at=made or dt.datetime.now(sq.tm.TZ).isoformat(timespec="seconds"),
                eligible=True, headline=dict(index=12.3, level="low", drivers=[]), content=None, evidence=[], **kw)


def test_firestore_store_roundtrip_and_ticker_query():
    st = fs.FirestoreForecastStore(FakeClient())
    assert st.get("9001", "2027Q1") is None
    st.put(rec("9001")); st.put(rec("9001", "2027Q2")); st.put(rec("9002"))
    assert st.get("9001", "2027Q1")["headline"]["index"] == 12.3
    assert sorted(r["target_quarter"] for r in st.for_ticker("9001")) == ["2027Q1", "2027Q2"]
    assert st.meta(st.for_ticker("9002"))["version"]


def test_document_id_is_ticker_and_quarter():
    c = FakeClient(); st = fs.FirestoreForecastStore(c, "forecast_scores")
    st.put(rec("2330")); assert list(c.colls["forecast_scores"].docs) == ["2330_2027Q1"]


def test_get_store_follows_the_environment(monkeypatch, tmp_path):
    monkeypatch.delenv("FINTRUST_FORECAST_STORE", raising=False)
    assert isinstance(fs.get_store(tmp_path), fs.FileForecastStore)
    monkeypatch.setenv("FINTRUST_FORECAST_STORE", "nonsense")
    with pytest.raises(ValueError):
        fs.get_store(tmp_path)


def test_score_company_with_firestore_store_scores_once_then_reads_the_store(exported, tmp_path):  # noqa: F811
    import shutil
    out = tmp_path / "out"
    shutil.copytree(exported["out"], out, ignore=shutil.ignore_patterns("forecast_scores.json*"))
    store, calls = fs.FirestoreForecastStore(FakeClient()), []
    r1, from1 = sq.score_company(exported["code"], "2020Q4", exported["fresh"], out, fetcher=_stub_fetch(calls), store=store)
    r2, from2 = sq.score_company(exported["code"], "2020Q4", exported["fresh"], out, fetcher=_stub_fetch(calls), store=store)
    assert (from1, from2) == (False, True) and len(calls) == 1 and r2["generated_at"] == r1["generated_at"]
    assert not (out / "forecast_scores.json").exists()  # nothing written to the local disk


def test_file_store_reads_what_score_quarter_wrote(tmp_path):
    sq.save(tmp_path, [rec("9001")], "2027Q1")
    st = fs.FileForecastStore(tmp_path)
    assert st.get("9001", "2027Q1")["ticker"] == "9001" and len(st.for_ticker("9001")) == 1
    assert st.meta([])["version"]
    st.put(rec("9002")); assert st.get("9002", "2027Q1")


def test_live_budget_is_shared_by_everyone(tmp_path, monkeypatch):
    from app.services import forecast_jobs as jobs
    from fastapi import HTTPException
    target = jobs.next_quarter()
    monkeypatch.setattr(jobs, "LIVE_PER_HOUR", 2); jobs._starts.clear()
    monkeypatch.setattr(jobs, "_dirs", lambda: (tmp_path / "live", tmp_path / "out"))

    class Err(Exception): pass

    def scorer(*a, **kw): raise Err()
    monkeypatch.setattr(jobs, "_scorer", lambda: (scorer, Err, lambda *a: None))
    jobs.create("9101", target); jobs.create("9102", target)
    with pytest.raises(HTTPException) as e:
        jobs.create("9103", target)
    assert e.value.status_code == 503 and int(e.value.headers["Retry-After"]) > 0
    jobs._starts.clear()


def test_read_api_serves_firestore_rows(monkeypatch, tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.routers import risk_ranking
    st = fs.FirestoreForecastStore(FakeClient())
    st.put(rec("9001")); hist = rec("9004"); hist["analysis_mode"] = "historical_backtest"; st.put(hist)
    monkeypatch.setenv("FINTRUST_FORECAST_STORE", "firestore"); monkeypatch.setenv("FINTRUST_RISK_EXPORT_DIR", str(tmp_path))
    monkeypatch.setattr(fs, "_FIRESTORE", st)
    api = FastAPI(); api.include_router(risk_ranking.router); c = TestClient(api)
    ok = c.get("/api/v1/research/risk/forecast/9001")
    assert ok.status_code == 200 and ok.json()["scores"][0]["ticker"] == "9001" and ok.json()["index_basis"]
    assert c.get("/api/v1/research/risk/forecast/9004").status_code == 404  # historical rows never served as a forecast
    assert c.get("/api/v1/research/risk/forecast/9999").status_code == 404


class FakeBlob:
    def __init__(self, bucket, name): self.bucket, self.name = bucket, name
    @property
    def size(self): return len(self.bucket.files[self.name])
    def exists(self): return self.name in self.bucket.files
    def reload(self): pass
    def download_to_filename(self, path):
        self.bucket.downloads.append(self.name)
        open(path, "wb").write(self.bucket.files[self.name])


class FakeBucket:
    def __init__(self, files): self.files, self.downloads = files, []
    def blob(self, name): return FakeBlob(self, name)


class FakeStorage:
    def __init__(self, files): self.b = FakeBucket(files)
    def bucket(self, name): assert name == "bkt"; return self.b


def test_model_sync_downloads_once_and_reports_missing(tmp_path):
    from scripts import model_sync
    st = FakeStorage({"model_export/model_headline.joblib": b"abc", "model_export/model_card.json": b"{}"})
    r1 = model_sync.sync(tmp_path, "bkt", client=st)
    assert r1["model_headline.joblib"] == "downloaded" and r1["risk_scores.json"] == "missing" and r1["model_content.joblib"] == "missing"
    assert (tmp_path / "model_headline.joblib").read_bytes() == b"abc" and not list(tmp_path.glob("*.part"))
    st.b.downloads.clear()
    r2 = model_sync.sync(tmp_path, "bkt", client=st)
    assert r2["model_headline.joblib"] == "present" and st.b.downloads == []


def test_model_sync_does_nothing_without_a_bucket_and_never_raises(tmp_path, monkeypatch):
    from scripts import model_sync
    monkeypatch.delenv("FINTRUST_MODEL_BUCKET", raising=False)
    assert model_sync.sync(tmp_path) == {}

    class Broken:
        def bucket(self, name): raise OSError("permission denied")
    out = model_sync.sync(tmp_path, "bkt", client=Broken())
    assert out["model_headline.joblib"] == "missing"


def test_seed_writes_every_record_by_document_id(tmp_path):
    from scripts import seed_forecast_store as seed
    sq.save(tmp_path, [rec("2330"), rec("2317")], "2027Q1")
    client = FakeClient(); st = fs.FirestoreForecastStore(client)
    assert seed.seed(tmp_path / "forecast_scores.json", st, dry_run=True) == ["2317_2027Q1", "2330_2027Q1"] and not client.colls["forecast_scores"].docs
    seed.seed(tmp_path / "forecast_scores.json", st)
    assert sorted(client.colls["forecast_scores"].docs) == ["2317_2027Q1", "2330_2027Q1"]


def test_verify_script_passes_on_a_healthy_deployment_and_fails_when_mops_is_blocked():
    from scripts import verify_forecast_deploy as v
    rec = dict(ticker="9001", target_quarter="2027Q1", analysis_mode="prospective", eligible=True, headline=dict(level="low"))
    state = dict(polls=0)

    def healthy(method, url, timeout=60.0):
        if url.endswith("model-card"): return 200, dict(success=True, data=dict(models=dict(headline={})))
        if "/jobs?" in url: return 200, dict(success=True, data=dict(job_id="a" * 32, status="queued", stage="queued"))
        if "/forecast/jobs/" in url:
            state["polls"] += 1
            return 200, dict(success=True, data=dict(job_id="a" * 32, status="completed" if state["polls"] > 1 else "running", stage="fetching", record=rec))
        if url.endswith("/forecast/2330"): return 200, dict(success=True, data=dict(scores=[rec]))
        return 200, dict(success=True, data=dict(scores=[rec]))
    res = v.run("https://x", "2330", "9001", fetch=healthy, sleep=lambda s: None, quarter="2027Q1")
    assert res and all(ok for _, ok in res)

    def blocked(method, url, timeout=60.0):
        if url.endswith("model-card"): return 200, dict(success=True, data=dict(models=dict(headline={})))
        if "/jobs?" in url: return 200, dict(success=True, data=dict(job_id="a" * 32, status="queued", stage="queued"))
        return 200, dict(success=True, data=dict(job_id="a" * 32, status="failed", message="目前無法取得公告資料，請稍後再試"))
    res = v.run("https://x", None, "9001", fetch=blocked, sleep=lambda s: None, quarter="2027Q1")
    assert not all(ok for _, ok in res)


def test_verify_script_can_require_the_semantic_signals():
    from scripts import verify_forecast_deploy as v
    base = dict(ticker="9001", target_quarter="2027Q1", analysis_mode="prospective", eligible=True, headline=dict(level="low"))
    sem = dict(axes=[dict(axis=str(i)) for i in range(8)])

    def fake(rec):
        def f(method, url, timeout=60.0):
            if url.endswith("model-card"): return 200, dict(success=True, data=dict(models=dict(headline={})))
            if "/jobs?" in url: return 200, dict(success=True, data=dict(job_id="a" * 32, status="queued", stage="queued"))
            if "/forecast/jobs/" in url: return 200, dict(success=True, data=dict(job_id="a" * 32, status="completed", stage="saving", record=rec))
            return 200, dict(success=True, data=dict(scores=[rec]))
        return f
    run = lambda rec, **k: v.run("https://x", "2330", "9001", fetch=fake(rec), sleep=lambda s: None, quarter="2027Q1", **k)
    assert all(ok for _, ok in run(dict(base, semantic=sem), require_semantic=True))
    assert all(ok for _, ok in run(base))  # not required: old records pass
    for bad in (base, dict(base, semantic=None), dict(base, semantic=dict(axes=[]))):
        res = run(bad, require_semantic=True)
        assert not all(ok for _, ok in res) and any("semantic" in n for n, ok in res if not ok)
