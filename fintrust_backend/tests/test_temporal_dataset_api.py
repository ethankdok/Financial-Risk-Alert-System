"""Synthetic fixtures: verify the job plumbing and gates, not research results."""
import random
import time
from datetime import datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.services import temporal_research_pipeline as p


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATASTORE_BACKEND", "sqlite")
    monkeypatch.setenv("TEMPORAL_DATABASE_PATH", str(tmp_path / "r.sqlite3"))
    monkeypatch.setenv("TEMPORAL_JOB_DIR", str(tmp_path / "jobs"))
    monkeypatch.delenv("INGESTION_API_TOKEN", raising=False)
    monkeypatch.setenv("APP_ENV", "test")
    from app.routers.temporal_dataset import router
    app = FastAPI()
    app.include_router(router)
    return TestClient(app), p.Store()


def fill(store, ticker, quarter_start, ok=True):
    random.seed(ticker)
    words = ["更正", "訂單", "增資", "法說會", "子公司", "營收", "存貨", "虧損"]
    rows = []
    for _ in range(25):
        day = (quarter_start - timedelta(days=random.randint(5, 600))).date().isoformat()
        rows.append(p.event("mops", ticker, random.choice(words) + random.choice(words), "", p.published(day, "09:00:00"),
                            "https://mops.twse.com.tw/x", {}))
    store.put("events", rows)
    for m in p.month_starts(datetime(2021, 9, 30, tzinfo=p.TZ), 60) + p.month_starts(datetime(2022, 9, 30, tzinfo=p.TZ), 60) + p.month_starts(datetime(2020, 9, 30, tzinfo=p.TZ), 60):
        p.coverage(store, ticker, "mops", m, "listing_parsed" if ok else "failed", 1)


def wait(c, job_id):
    for _ in range(200):
        j = c.get(f"/api/v1/research/temporal/dataset/jobs/{job_id}").json()
        if j["state"] in ("done", "failed"):
            return j
        time.sleep(0.1)
    raise AssertionError("timeout")


def test_job_blocks_supervised_without_controls(client):
    c, store = client
    fill(store, "8084", datetime(2021, 10, 1, tzinfo=p.TZ))
    r = c.post("/api/v1/research/temporal/dataset/jobs", json={"samples": [{"ticker": "8084", "target_quarter": "2021Q4", "y": 1}], "collect": False})
    assert r.status_code == 202
    j = wait(c, r.json()["id"])
    assert j["state"] == "done" and j["report"]["training_ready"] is False
    assert "blocked" in j["report"]["supervised"]
    rows = c.get(f"/api/v1/research/temporal/dataset/jobs/{j['id']}/samples").json()["rows"]
    assert rows[0]["ticker"] == "8084" and rows[0]["eligible"] == "True"


def test_job_runs_supervised_when_gates_pass(client):
    c, store = client
    spec = [("8084", "2021Q4", "A"), ("2358", "2022Q4", "B"), ("4132", "2020Q4", "C")]
    samples = []
    for case, q, ind in spec:
        fill(store, case, datetime(2021, 10, 1, tzinfo=p.TZ))
        samples.append({"ticker": case, "target_quarter": q, "y": 1, "industry": ind})
        for k in range(4):
            tk = f"9{ord(ind)}{k}"[:4]
            fill(store, tk, datetime(2021, 10, 1, tzinfo=p.TZ))
            samples.append({"ticker": tk, "target_quarter": q, "y": 0, "industry": ind})
    r = c.post("/api/v1/research/temporal/dataset/jobs", json={"samples": samples, "collect": False})
    j = wait(c, r.json()["id"])
    assert j["state"] == "done", j
    sup = j["report"]["supervised"]
    assert "blocked" not in sup and "text_event|logreg_l2" in sup["results"]


def test_validation_and_single_job_guard(client):
    c, _ = client
    bad = c.post("/api/v1/research/temporal/dataset/jobs", json={"samples": [{"ticker": "8084", "target_quarter": "2021Q4", "y": 0}]})
    assert bad.status_code == 422                       # known case cannot be a control
    assert c.get("/api/v1/research/temporal/dataset/jobs/doesnotexist").status_code == 404


def test_use_gdelt_needs_server_side_folder_never_a_client_path(client, monkeypatch):
    c, _ = client
    monkeypatch.delenv("FINTRUST_FRESH_ROOT", raising=False)
    body = {"samples": [{"ticker": "8084", "target_quarter": "2021Q4", "y": 1, "industry": "29"}], "use_gdelt": True, "collect": False}
    r = c.post("/api/v1/research/temporal/dataset/jobs", json=body)
    assert r.status_code == 422 and "FINTRUST_FRESH_ROOT" in r.text
