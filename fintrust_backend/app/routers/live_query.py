"""Request-driven, cancellable live analysis jobs.

Production uses Firestore transactions; no in-memory cross-instance state.
Each advance request owns a bounded subprocess. Cancel marks the job atomically;
the owning request observes it and kills its process group. No background thread
or Cloud Run CPU-after-response assumption.
"""
from __future__ import annotations

import asyncio
import copy
import json
import os
import re
import secrets
import signal
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from functools import lru_cache
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

router = APIRouter(prefix="/api/v1/financial/live-query", tags=["live-company-query"])
COLLECTION = "fintrust_live_query_jobs_v1"
TERMINAL = {"complete", "cancelled", "failed"}
TTL_SECONDS = 900
STEP_TIMEOUT = 48
LEASE_SECONDS = 75
MAX_ACTIVE = 4
MAX_STARTS = 12
_guard = threading.RLock()
_local = {}
_local_gate = {"active": {}, "starts": []}


class JobInput(BaseModel):
    ticker: str = Field(pattern=r"^\d{4,6}$")
    period: str | None = Field(default=None, pattern=r"^20\d{2}Q[1-4]$")
    report_type: Literal["annual","quarter"] = "quarter"


def now():
    return time.time()


def latest_period():
    # Conservative published-quarter dates for ordinary listed/OTC companies.
    d = datetime.now(timezone(timedelta(hours=8))).date()
    if (d.month,d.day) >= (11,14):
        return f"{d.year}Q3"
    if (d.month,d.day) >= (8,14):
        return f"{d.year}Q2"
    if (d.month,d.day) >= (5,15):
        return f"{d.year}Q1"
    if (d.month,d.day) >= (3,31):
        return f"{d.year-1}Q4"
    return f"{d.year-1}Q3"

def period_index(period):
    year, q = period.split("Q")
    return int(year)*4+int(q)-1

def required_periods(period, report_type="quarter"):
    n = period_index(period)
    needed = set()
    for k in (n,n-4,n-8):
        needed.add(k)
        if k%4 != 3:
            needed.update((k-4,k-(k%4+1)))
    # Quarter model needs preceding YTD for the selected quarter, including Q4.
    if report_type == "quarter" and n%4: needed.add(n-1)
    # Latest target first; no downloading dates after the requested period.
    return [f"{k//4}Q{k%4+1}" for k in sorted(needed,reverse=True)]

def new_job(data):
    latest = latest_period()
    latest_annual = latest if latest.endswith('Q4') else str(int(latest[:4])-1)+'Q4'
    period = data.period or (latest_annual if data.report_type == 'annual' else latest)
    if data.report_type == 'annual' and not period.endswith('Q4'):
        raise HTTPException(400, '年報分析僅接受年度 Q4 財報')
    if period < "2019Q1" or period > latest_period():
        raise HTTPException(400, "指定期間尚未到申報期限或超出支援範圍")
    return {"id": secrets.token_hex(24), "ticker": data.ticker,
            "period": period, "report_type": data.report_type, "required_periods": required_periods(period, data.report_type),
            "state": "ready", "stage": "company", "index": 0, "periods": [],
            "created_at": now(), "expires_at": datetime.now(timezone.utc) + timedelta(seconds=TTL_SECONDS),
            "expires_epoch": now() + TTL_SECONDS, "lease_until": 0, "cancel_requested": False}


def expired(job):
    return job["expires_epoch"] <= now()


def public(job):
    result={k: v for k, v in job.items() if k not in {"lease", "lease_until", "expires_at", "expires_epoch"}}
    result["periods"]=[{k:v for k,v in r.items() if k!="_model_text"} for r in job.get("periods",[])]
    return result


def valid_id(job_id):
    if not re.fullmatch(r"[0-9a-f]{48}", job_id):
        raise HTTPException(404, "查無此任務")


def gate_update(gate, job_id, expiry):
    current = now()
    active = {k: v for k, v in gate.get("active", {}).items() if v > current}
    starts = [x for x in gate.get("starts", []) if x > current - 300]
    if len(active) >= MAX_ACTIVE or len(starts) >= MAX_STARTS:
        raise HTTPException(429, "目前即時查詢忙碌，請稍後再試")
    active[job_id] = expiry
    return {"active": active, "starts": starts + [current]}


def local_allowed():
    # Never silently fall back to process-local state in production.
    if os.getenv("APP_ENV", "").lower() == "production":
        raise HTTPException(503, "即時任務需 Firestore")
    return True


def firestore_enabled():
    return os.getenv("DATASTORE_BACKEND", "sqlite").lower() == "firestore"


@lru_cache(maxsize=1)
def fs():
    from google.cloud import firestore
    return firestore.Client(project=os.getenv("GOOGLE_CLOUD_PROJECT") or None)


def start(data):
    job = new_job(data)
    if firestore_enabled():
        from google.cloud import firestore
        client = fs()
        ref = client.collection(COLLECTION).document(job["id"])
        gate_ref = client.collection(COLLECTION).document("_gate")
        @firestore.transactional
        def create(tx):
            gate = gate_ref.get(transaction=tx).to_dict() or {}
            tx.set(gate_ref, gate_update(gate, job["id"], job["expires_epoch"]))
            tx.create(ref, job)
        create(client.transaction())
    else:
        local_allowed()
        with _guard:
            for key in list(_local):
                if expired(_local[key]):
                    del _local[key]
            _local_gate.update(gate_update(_local_gate, job["id"], job["expires_epoch"]))
            _local[job["id"]] = copy.deepcopy(job)
    return job


def get(job_id):
    valid_id(job_id)
    if firestore_enabled():
        job = fs().collection(COLLECTION).document(job_id).get().to_dict()
    else:
        local_allowed()
        with _guard:
            job = copy.deepcopy(_local.get(job_id))
    if not job or expired(job):
        raise HTTPException(404, "查無此任務或已過期")
    return job


def mutate(job_id, change):
    """Atomically change job and free active slot when terminal."""
    valid_id(job_id)
    if firestore_enabled():
        from google.cloud import firestore
        client = fs()
        ref = client.collection(COLLECTION).document(job_id)
        gate_ref = client.collection(COLLECTION).document("_gate")
        @firestore.transactional
        def transaction(tx):
            job = ref.get(transaction=tx).to_dict()
            if not job or expired(job):
                raise HTTPException(404, "查無此任務或已過期")
            result = change(job)
            gate = gate_ref.get(transaction=tx).to_dict() or {} if result["state"] in TERMINAL else None
            tx.set(ref, result)
            if gate is not None:
                active = dict(gate.get("active", {}))
                active.pop(job_id, None)
                tx.set(gate_ref, {"active": active, "starts": gate.get("starts", [])})
            return result
        return transaction(client.transaction())
    local_allowed()
    with _guard:
        job = copy.deepcopy(_local.get(job_id))
        if not job or expired(job):
            raise HTTPException(404, "查無此任務或已過期")
        result = change(job)
        _local[job_id] = copy.deepcopy(result)
        if result["state"] in TERMINAL:
            _local_gate["active"].pop(job_id, None)
        return result


def claim(job):
    if job["state"] in TERMINAL:
        return job
    if job["cancel_requested"]:
        if job["lease_until"] <= now():
            job.update(state="cancelled", stage="cancelled", lease_until=0)
        return job
    if job["state"] == "running" and job["lease_until"] > now():
        raise HTTPException(409, "此任務已有執行中的階段")
    job.update(state="running", lease=secrets.token_hex(16), lease_until=now() + LEASE_SECONDS)
    return job


def worker_data(job):
    stage = job["stage"]
    if stage == "company":
        return {"ticker": job["ticker"]}
    if stage == "download":
        period=job["required_periods"][job["index"]]
        prior=str(int(job["period"][:4])-1)+job["period"][4:]
        return {"company":job["company"],"period":period,"include_model_text":period in {job["period"],prior}}
    if stage in {"calculate","model"}:
        return {"company": job["company"], "period": job["period"], "periods": job["periods"], "report_type":job.get("report_type","quarter")}
    if stage == "news":
        return {"company": job["company"]}
    if stage == "screen":
        return {"articles": job["news"]["articles"]}
    if stage in {"disclosures","conferences"}:
        return {"company":job["company"],"mops_blocked":any(r.get("status")=="blocked" for r in job["periods"]), "disclosures":job.get("disclosures",{})}
    raise ValueError("Unknown stage")


def accept(job, lease, output):
    # A late worker cannot overwrite cancellation or a new owner's lease.
    if job["state"] != "running" or job.get("lease") != lease or job["cancel_requested"]:
        return job
    stage = job["stage"]
    if not output.get("ok"):
        if stage == "download":
            per = job["required_periods"][job["index"]]
            output = {"ok": True, "data": {"code": job["ticker"], "period": per, "scope": "cr",
                "status": "timeout_or_error", "source_url": "https://mops.twse.com.tw/"}}
        elif stage == "model":
            output={"ok":True,"data":[]}
        elif stage == "news":
            output = {"ok": True, "data": {"status": "source_unavailable", "articles": [], "source": "中央通訊社"}}
        elif stage == "screen":
            job["news"]["articles"] = [{**a, "model_result": {"status": "unavailable"}} for a in job["news"]["articles"]]
            job.update(state="ready", stage="disclosures", lease_until=0)
            return job
        elif stage in {"disclosures","conferences"}:
            output = {"ok":True,"data":{"status":"source_unavailable","items":[],"mops_blocked":True}}
        else:
            job.update(state="failed", error=output.get("error", "階段未完成"), lease_until=0)
            return job
    value = output["data"]
    job.update(state="ready", lease_until=0)
    if stage == "company":
        job.update(company=value, stage="download")
    elif stage == "download":
        job["periods"].append(value)
        job["index"] += 1
        if value.get("status") == "blocked":
            # Honor MOPS upstream refusal; do not retry or continue this job's downloads.
            for per in job["required_periods"][job["index"]:]:
                job["periods"].append({"code":job["ticker"],"period":per,"scope":"cr","status":"not_attempted"})
            job["index"] = len(job["required_periods"])
        if job["index"] >= len(job["required_periods"]):
            job["stage"] = "calculate"
    elif stage == "calculate":
        job.update(financial=value, stage="model")
    elif stage == "model":
        job.update(risk_models=value,stage="news")
        for r in job["periods"]:r.pop("_model_text",None)
    elif stage == "news":
        job.update(news=value, stage="screen")
    elif stage == "screen":
        job["news"]["articles"] = value
        job["stage"] = "disclosures"
    elif stage == "disclosures":
        job.update(disclosures=value, stage="conferences")
    elif stage == "conferences":
        job.update(conferences=value, state="complete", stage="complete")
    return job


def cancel_change(job):
    if job["state"] not in TERMINAL:
        if job["state"] in {"running", "cancelling"} and job["lease_until"] > now():
            job.update(cancel_requested=True, state="cancelling")
        else:
            job.update(cancel_requested=True, state="cancelled", stage="cancelled", lease_until=0)
    return job


def finish_cancelled(job, lease):
    if job.get("lease") == lease and job.get("cancel_requested"):
        job.update(state="cancelled", stage="cancelled", lease_until=0)
    return job


async def kill_group(process):
    if process.returncode is None:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    await process.wait()


async def execute(job, request):
    with tempfile.TemporaryDirectory(prefix="fintrust-live-") as tmp:
        source = Path(tmp) / "input.json"
        target = Path(tmp) / "output.json"
        source.write_text(json.dumps({"stage": job["stage"], "data": worker_data(job)}, ensure_ascii=False), encoding="utf-8")
        proc = await asyncio.create_subprocess_exec(sys.executable, "-m", "app.services.live_query_worker",
            str(source), str(target), stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
            start_new_session=True, env={**os.environ, "TMPDIR": tmp})
        deadline = time.monotonic() + STEP_TIMEOUT
        try:
            while proc.returncode is None:
                await asyncio.sleep(1.5)
                current = await asyncio.wait_for(asyncio.to_thread(get, job["id"]), timeout=6)
                if current["cancel_requested"] or current.get("lease") != job["lease"]:
                    return None
                if await request.is_disconnected():
                    await asyncio.to_thread(mutate, job["id"], cancel_change)
                    return None
                if time.monotonic() >= deadline:
                    return {"ok": False, "error": "資料來源逾時"}
            if proc.returncode != 0 or not target.is_file() or target.stat().st_size > 500_000:
                return {"ok": False, "error": "資料處理失敗"}
            return json.loads(target.read_text(encoding="utf-8"))
        finally:
            await kill_group(proc)


@lru_cache(maxsize=1)
def runtime_health():
    from app.services.live_query_worker import CASES_ROOT
    required = ("fetcher.py","pipeline.py","financials.py","config/settings.json")
    source_ready = all((CASES_ROOT / name).is_file() for name in required)
    try:
        from cofacts_screening import screen
        model_ready = screen("保證獲利，現在馬上買進股票，加入投資群組。").get("status") == "screened"
    except (ImportError, OSError, ValueError):
        model_ready = False
    from app.services.dual_model import runtime_ready
    return {"cases_runtime": source_ready, "cofacts_runtime": model_ready,"dual_runtime":runtime_ready()}


@router.get("/health")
async def live_query_health():
    return await asyncio.to_thread(runtime_health)


@router.post("/model/predict")
async def raw_model_prediction(request: Request):
    from app.services.dual_model import core
    if int(request.headers.get("content-length","0") or "0")>16384:
        raise HTTPException(413,"Input too large")
    try:
        body=await request.body()
        if len(body)>16384:raise HTTPException(413,"Input too large")
        payload=json.loads(body)
        return await asyncio.to_thread(core(),payload)
    except (OSError,ImportError):raise HTTPException(503,"Model unavailable")
    except ValueError as exc:raise HTTPException(getattr(exc,"code",422),str(exc))


@router.get("/model/company/{ticker}/{period}")
async def archived_company_prediction(ticker:str,period:str,report_type:Literal["annual","quarter"]|None=None):
    if not re.fullmatch(r"\d{4}",ticker) or not re.fullmatch(r"20\d{2}Q[1-4]",period):raise HTTPException(400,"Invalid company or period")
    from app.services.dual_model import company_models
    if report_type=="annual" and not period.endswith("Q4"):
        raise HTTPException(400,"年報分析僅接受年度 Q4 財報")
    return {"risk_models":await asyncio.to_thread(company_models,ticker,period,(),report_type)}


@router.post("/jobs")
async def create_job(data: JobInput):
    if os.getenv("APP_ENV", "").lower() == "production":
        ready = await asyncio.to_thread(runtime_health)
        if not ready["cases_runtime"]:
            raise HTTPException(503, "原始財報處理模組尚未安裝")
    return public(await asyncio.to_thread(start, data))


@router.get("/jobs/{job_id}")
async def status(job_id: str):
    job = await asyncio.to_thread(get, job_id)
    if job["state"] == "cancelling" and job["lease_until"] <= now():
        job = await asyncio.to_thread(mutate, job_id, cancel_change)
    return public(job)


@router.post("/jobs/{job_id}/cancel")
async def cancel(job_id: str):
    return public(await asyncio.to_thread(mutate, job_id, cancel_change))


@router.post("/jobs/{job_id}/advance")
async def advance(job_id: str, request: Request):
    job = await asyncio.to_thread(mutate, job_id, claim)
    if job["state"] != "running":
        return public(job)
    try:
        result = await execute(job, request)
    except (OSError, ValueError, HTTPException, TimeoutError):
        result = {"ok": False, "error": "資料處理失敗"}
    if result is None:
        return public(await asyncio.to_thread(mutate, job_id, lambda j: finish_cancelled(j, job["lease"])))
    return public(await asyncio.to_thread(mutate, job_id, lambda j: finish_cancelled(j, job["lease"]) if j.get("cancel_requested") else accept(j, job["lease"], result)))
