"""Read-only early-warning risk ranking written by scripts/export_model.py.

Serves data/model_export/risk_scores.json (override with FINTRUST_RISK_EXPORT_DIR). The score is a ranking inside an
industry and target quarter, not a probability and not a verdict about a company; the model card lists the limits.
Read-only like the historical research views: the browser reaches it through the Flask proxy, never directly.
"""
from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, HTTPException, Path as PathParam, Query

router = APIRouter(prefix="/api/v1/research/risk", tags=["risk-ranking"])
DEFAULT_DIR = Path(__file__).resolve().parents[2] / "data" / "model_export"
DISCLAIMER = "風險排名僅為同產業內的相對排序，不是機率，也不是對任何公司的判斷；請參閱模型卡的限制。"


def _dir() -> Path:
    return Path(os.getenv("FINTRUST_RISK_EXPORT_DIR") or DEFAULT_DIR)


@lru_cache(maxsize=4)
def _load(path: str, mtime: float) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _read(name: str) -> dict:
    f = _dir() / name
    if not f.is_file():
        raise HTTPException(status_code=503, detail="Risk model export not found; run scripts.export_model first.")
    return _load(str(f), f.stat().st_mtime)


@router.get("/model-card")
def model_card():
    card = dict(_read("model_card.json"))
    card["models"] = {k: {f: v for f, v in m.items() if f != "reference_scores"} for k, m in card.get("models", {}).items()}
    return card


@router.get("/ranking")
def ranking(industry: str | None = Query(None, max_length=4), target_quarter: str | None = Query(None, pattern=r"^\d{4}Q[1-4]$"),
            model: str = Query("headline", pattern="^(headline|content)$"), limit: int = Query(20, ge=1, le=500)):
    data = _read("risk_scores.json")
    rows = [r for r in data["scores"] if model in r and (industry is None or r["industry"] == industry)
            and (target_quarter is None or r["target_quarter"] == target_quarter)]
    rows.sort(key=lambda r: r[model]["rank"])
    return dict(version=data["version"], model=model, disclaimer=DISCLAIMER, count=len(rows), scores=rows[:limit])


@router.get("/companies/{ticker}")
def company(ticker: str = PathParam(..., pattern=r"^\d{4,6}$")):
    data = _read("risk_scores.json")
    rows = [r for r in data["scores"] if r["ticker"] == ticker]
    if not rows:
        raise HTTPException(status_code=404, detail="No risk score for this company.")
    return dict(version=data["version"], disclaimer=DISCLAIMER, scores=rows)

@router.get("/forecast/{ticker}")
def forecast(ticker: str = PathParam(..., pattern=r"^\d{4,6}$")):
    """Read batch-generated prospective rows; never fetch or score on request."""
    try:
        data = _read("forecast_scores.json")
    except (OSError, ValueError):
        raise HTTPException(status_code=503, detail="Forecast export unavailable.")
    if not isinstance(data, dict) or not isinstance(data.get("scores"), list):
        raise HTTPException(status_code=503, detail="Invalid forecast export.")
    rows = [r for r in data["scores"] if isinstance(r, dict) and str(r.get("ticker")) == ticker
            and r.get("analysis_mode") == "prospective"]
    if not rows:
        raise HTTPException(status_code=404, detail="No prospective forecast for this company.")
    return dict(version=data.get("version"), generated_at=data.get("generated_at"),
                index_basis=data.get("index_basis"), scores=rows)

@router.post("/forecast/{ticker}/jobs")
def create_forecast_job(ticker: str = PathParam(..., pattern=r"^\d{4,6}$"), target_quarter: str = Query(..., pattern=r"^\d{4}Q[1-4]$")):
    from app.services import forecast_jobs
    return forecast_jobs.create(ticker, target_quarter)

@router.get("/forecast/jobs/{job_id}")
def forecast_job(job_id: str = PathParam(..., pattern=r"^[a-f0-9]{32}$")):
    from app.services import forecast_jobs
    result = forecast_jobs.get(job_id)
    if result["status"] == "failed":
        raise HTTPException(result.get("error_status", 503), result.get("message", "目前無法完成預警分析，請稍後再試"))
    return result

@router.post("/forecast/jobs/{job_id}/cancel")
def cancel_forecast_job(job_id: str = PathParam(..., pattern=r"^[a-f0-9]{32}$")):
    from app.services import forecast_jobs
    return forecast_jobs.cancel(job_id)
