"""API worker integration using original scorer and injected download for offline tests."""
import datetime as dt
import json
import time
from pathlib import Path
from threading import Event
from unittest.mock import patch
import pytest
from app.services import forecast_jobs as jobs
from scripts import score_quarter as sq

def await_job(j):
    for _ in range(400):
        row=jobs.get(j["job_id"])
        if row["status"] in jobs.TERMINAL:return row
        time.sleep(.02)
    pytest.fail("job did not finish")

def test_queue_store_cache_and_cancel(tmp_path,monkeypatch):
    # No prediction is computed here: synthetic scorer exercises orchestration only.
    target=jobs.next_quarter()
    record=dict(ticker="9001",target_quarter=target,analysis_mode="prospective",headline={"index":33.1,"level":"low"},eligible=True)
    stages=[]
    class DownloadError(Exception): pass
    def scorer(ticker,target,*,fresh,export_dir,max_age_hours,on_stage):
        for s in ("fetching","scoring","saving"):
            on_stage(s);stages.append(s)
        export_dir.mkdir(exist_ok=True)
        (export_dir/"forecast_scores.json").write_text(json.dumps({"scores":[record]}))
        return record,False
    def stored(export,ticker,target,age):
        p=export/"forecast_scores.json"
        return json.loads(p.read_text())["scores"][0] if p.exists() else None
    monkeypatch.setattr(jobs,"_scorer",lambda:(scorer,DownloadError,stored))
    monkeypatch.setattr(jobs,"_dirs",lambda:(tmp_path/"live",tmp_path/"out"))
    j=jobs.create("9001",target)
    assert j["status"]=="queued"
    done=await_job(j)
    assert done["record"]==record and stages==["fetching","scoring","saving"]
    assert jobs.create("9001",target)["from_store"] is True
    gate=Event();entered=Event()
    def slow(*a,on_stage,**kw):
        on_stage("fetching");entered.set();gate.wait(3);on_stage("scoring")
        pytest.fail("cancelled job reached scoring")
    monkeypatch.setattr(jobs,"_scorer",lambda:(slow,DownloadError,lambda *a:None))
    j=jobs.create("9002",target);assert entered.wait(2)
    assert jobs.cancel(j["job_id"])["status"]=="cancelled";gate.set()
    assert await_job(j)["status"]=="cancelled"
    def failed(*a,**kw):raise DownloadError("blocked")
    monkeypatch.setattr(jobs,"_scorer",lambda:(failed,DownloadError,lambda *a:None))
    result=await_job(jobs.create("9003",target))
    assert result["status"]=="failed" and result["error_status"]==503
    assert result["message"]=="目前無法取得公告資料，請稍後再試"
