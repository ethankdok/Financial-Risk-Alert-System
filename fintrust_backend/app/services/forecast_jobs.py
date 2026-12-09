"""Bounded single-process forecast worker. Scoring is delegated to score_quarter unchanged."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Lock, Event
import os
import time
import uuid
import logging
from fastapi import HTTPException

_lock = Lock()
_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="forecast")
_jobs = {}
MAX_JOBS = 32
LIVE_PER_HOUR = int(os.getenv("FINTRUST_LIVE_JOBS_PER_HOUR") or 30)  # new MOPS downloads this service starts per hour, all users together
_starts = deque()
TTL = 3600
TERMINAL = {"completed", "failed", "cancelled"}
TZ = timezone(timedelta(hours=8))

class Cancelled(Exception):
    pass

def next_quarter():
    now = datetime.now(TZ)
    n = now.year * 4 + (now.month - 1) // 3 + 1
    return f"{n // 4}Q{n % 4 + 1}"

def _scorer():
    """(score one company, download-error type, stored-and-young record). The record store is the file or Firestore, FINTRUST_FORECAST_STORE."""
    from scripts.score_quarter import score_company, LiveScoreError, young_enough
    from scripts.forecast_store import get_store

    def stored(export, ticker, target, age):
        row = get_store(export).get(ticker, target)
        return young_enough(row, age) if row else None

    def scorer(ticker, target, **kw):
        return score_company(ticker, target, store=get_store(kw["export_dir"]), **kw)
    return scorer, LiveScoreError, stored

def _dirs():
    root = Path(__file__).resolve().parents[2]
    return Path(os.getenv("FINTRUST_LIVE_DIR") or root / "fintrust_live"), Path(os.getenv("FINTRUST_RISK_EXPORT_DIR") or root / "data/model_export")

def _snapshot(j):
    return {k: v for k, v in j.items() if k not in ("cancel", "updated", "future")}

def _update(j, **kw):
    with _lock:
        if j["status"] == "cancelled":
            return
        j.update(kw, updated=time.monotonic())

def _work(j, scorer, error_type, fresh, export):
    def stage(name):
        if j["cancel"].is_set():
            raise Cancelled()
        _update(j, status="running", stage=name)
    try:
        if j["cancel"].is_set():
            return
        record, cached = scorer(j["ticker"], j["target_quarter"], fresh=fresh, export_dir=export,
                                max_age_hours=24, on_stage=stage)
        _update(j, status="completed", stage="cached" if cached else "saving", record=record, from_store=cached)
    except Cancelled:
        _update(j, status="cancelled")
    except ValueError:
        _update(j, status="failed", error_status=400, message="公司代號或季度格式錯誤")
    except error_type:
        _update(j, status="failed", error_status=503, message="目前無法取得公告資料，請稍後再試")
    except Exception:
        logging.getLogger(__name__).exception("Forecast worker failed")
        _update(j, status="failed", error_status=503, message="目前無法完成預警分析，請稍後再試")

def create(ticker, target):
    if target != next_quarter():
        raise HTTPException(400, "僅能查詢下一季度的現場預警")
    try:
        scorer, error_type, stored = _scorer()
        fresh, export = _dirs()
        cached = stored(export, ticker, target, 24)
    except Exception:
        raise HTTPException(503, "目前無法完成預警分析，請稍後再試")
    if cached is not None:
        return dict(status="completed", stage="cached", ticker=ticker, target_quarter=target, record=cached, from_store=True)
    with _lock:
        for k in list(_jobs):
            if _jobs[k]["status"] in TERMINAL and time.monotonic()-_jobs[k]["updated"]>TTL:
                del _jobs[k]
        if len(_jobs)>=MAX_JOBS:
            finished = sorted((v for v in _jobs.values() if v["status"] in TERMINAL), key=lambda v:v["updated"])
            for v in finished:
                if len(_jobs)<MAX_JOBS: break
                del _jobs[v["job_id"]]
        if len(_jobs)>=MAX_JOBS:
            raise HTTPException(503, "查詢繁忙，請稍後再試", headers={"Retry-After": "60"})
        now=time.monotonic()
        while _starts and now-_starts[0]>3600:
            _starts.popleft()
        if len(_starts)>=LIVE_PER_HOUR:  # protects the MOPS connection of the whole service, whoever asks
            raise HTTPException(503, "查詢繁忙，請稍後再試", headers={"Retry-After": str(int(3600-(now-_starts[0]))+1)})
        _starts.append(now)
        job_id=uuid.uuid4().hex
        j=dict(job_id=job_id,ticker=ticker,target_quarter=target,status="queued",stage="queued",cancel=Event(),updated=time.monotonic())
        _jobs[job_id]=j
        j["future"]=_pool.submit(_work,j,scorer,error_type,fresh,export)
        return _snapshot(j)

def get(job_id):
    with _lock:
        j=_jobs.get(job_id)
        if j is None:
            raise HTTPException(404,"查詢工作不存在或已過期")
        return _snapshot(j)

def cancel(job_id):
    with _lock:
        j=_jobs.get(job_id)
        if j is None:
            raise HTTPException(404,"查詢工作不存在或已過期")
        if j["status"] not in TERMINAL:
            j["cancel"].set()
            j["future"].cancel()
            j.update(status="cancelled",updated=time.monotonic())
        return _snapshot(j)
