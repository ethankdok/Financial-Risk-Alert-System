"""Protected research jobs: collect -> clean/feature-engineer -> cluster/evaluate, all from the research Store.

One job at a time (MOPS must be polled slowly). The result is a research report, never a serving model:
training_ready stays false and supervised scores appear only when coverage/label gates pass (see scripts/temporal_mining).
On Cloud Run use DATASTORE_BACKEND=firestore and a CPU-always-allocated instance; a background thread is otherwise throttled.
"""
from __future__ import annotations

import json
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.routers.financial import require_ingestion_token
from app.services import temporal_research_pipeline as p
from scripts import gdelt_features as gdelt
from scripts import temporal_dataset as td
from scripts import temporal_mining as tm

router = APIRouter(prefix="/api/v1/research/temporal/dataset", tags=["temporal-dataset"],
                   dependencies=[Depends(require_ingestion_token)])
_LOCK = threading.Lock()


def _dir() -> Path:
    d = Path(os.getenv("TEMPORAL_JOB_DIR", "./data/temporal_jobs"))
    d.mkdir(parents=True, exist_ok=True)
    return d


class Sample(BaseModel):
    ticker: str
    target_quarter: str
    y: int | None = Field(default=None, description="1 = fixed project case, 0 = provisional control, null = not yet labeled")
    industry: str | None = None


class JobRequest(BaseModel):
    samples: list[Sample] = Field(min_length=1, max_length=5000)
    months: int = Field(24, ge=6, le=60)
    collect: bool = Field(True, description="poll MOPS yearly listings for missing windows before mining")
    max_requests: int = Field(100, ge=1, le=500)
    sleep_seconds: float = Field(2.0, ge=1.0, le=30.0)
    retry_partial: bool = False
    sources: list[str] = Field(["mops"], description="event sources used as FEATURES; only sources with a queryable history (train/serve parity)")
    use_gdelt: bool = Field(False, description="add numeric GDELT tone features from the server-side folder FINTRUST_FRESH_ROOT "
                                              "(gdelt_news_candidates.jsonl); a client never supplies a path")
    financials: list[dict[str, Any]] | None = Field(
        default=None, max_length=20000,
        description="optional rows (code, period, M_Score, F_Score, DSRI...) from the verified iXBRL pipeline")


def _write(job_id: str, **fields):
    path = _dir() / f"{job_id}.json"
    cur = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    cur.update(fields, updated_at=datetime.now(timezone.utc).isoformat())
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(cur, ensure_ascii=False, default=float), encoding="utf-8")
    tmp.replace(path)


def _run(job_id: str, req: JobRequest, samples: list[dict]):
    try:
        store = p.Store()
        collected = None
        if req.collect:
            _write(job_id, state="collecting")
            collected = td.collect(store, samples, req.months, req.max_requests, req.sleep_seconds, req.retry_partial)
        _write(job_id, state="mining", collection=collected)
        cohort, events, cov = tm.store_loader(store, samples)
        out = _dir() / job_id
        gd = gdelt.load_gdelt(Path(os.environ["FINTRUST_FRESH_ROOT"])) if req.use_gdelt else None
        report = tm.run(cohort, events, cov, tm.financials_from_rows(req.financials), out, req.months, req.sources, gd)
        _write(job_id, state="done", report=report, output_dir=str(out))
    except Exception as exc:  # job state must never stay "running" after a crash
        _write(job_id, state="failed", error=f"{type(exc).__name__}: {str(exc)[:300]}")
    finally:
        _LOCK.release()


@router.post("/jobs", status_code=202)
def start_job(req: JobRequest):
    if not set(req.sources) <= tm.HISTORICAL_SOURCES:
        raise HTTPException(422, f"sources must be within {sorted(tm.HISTORICAL_SOURCES)}; snapshot-only feeds "
                                 f"{sorted(tm.SNAPSHOT_ONLY_SOURCES)} have no history and cannot feed training features")
    if req.use_gdelt and not (os.environ.get("FINTRUST_FRESH_ROOT") and
                              (Path(os.environ["FINTRUST_FRESH_ROOT"]) / "gdelt_news_candidates.jsonl").is_file()):
        raise HTTPException(422, "use_gdelt needs FINTRUST_FRESH_ROOT to point at a folder holding gdelt_news_candidates.jsonl")
    try:
        samples = td.validate_candidates([s.model_dump() for s in req.samples])
    except (ValueError, KeyError) as exc:
        raise HTTPException(422, str(exc)) from exc
    if not _LOCK.acquire(blocking=False):
        raise HTTPException(409, "another dataset job is running")
    job_id = uuid.uuid4().hex[:12]
    _write(job_id, id=job_id, state="queued", samples=len(samples), months=req.months,
           created_at=datetime.now(timezone.utc).isoformat())
    threading.Thread(target=_run, args=(job_id, req, samples), daemon=True).start()
    return {"id": job_id, "state": "queued"}


def _read(job_id: str) -> dict:
    if not job_id.isalnum():
        raise HTTPException(422, "invalid job id")
    path = _dir() / f"{job_id}.json"
    if not path.exists():
        raise HTTPException(404, "unknown job")
    return json.loads(path.read_text(encoding="utf-8"))


@router.get("/jobs/{job_id}")
def job(job_id: str):
    """State plus the metrics report once done (clustering metrics; supervised metrics only if gates passed)."""
    return _read(job_id)


@router.get("/jobs/{job_id}/samples")
def job_samples(job_id: str, limit: int = Query(500, ge=1, le=5000)):
    """Sample-level engineered features (one row per company x target quarter)."""
    import csv
    j = _read(job_id)
    f = Path(j.get("output_dir", "")) / "samples_features.csv"
    if j.get("state") != "done" or not f.exists():
        raise HTTPException(409, "job not finished")
    with f.open(encoding="utf-8-sig", newline="") as fh:
        return {"rows": list(csv.DictReader(fh))[:limit]}
