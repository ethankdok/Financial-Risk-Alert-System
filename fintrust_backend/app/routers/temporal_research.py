"""Protected research endpoints; no public paid-source or backfill trigger."""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.routers.financial import require_ingestion_token
from app.services import temporal_research_pipeline as p

router = APIRouter(prefix="/api/v1/research/temporal",
                   tags=["temporal-research"], dependencies=[Depends(require_ingestion_token)])


class DailyRequest(BaseModel):
    tickers: list[str] = Field(min_length=1, max_length=200)


class NewsRequest(BaseModel):
    aliases: list[str] = Field(min_length=1, max_length=20)


class NewsImport(BaseModel):
    source: Literal["cna_licensed", "cnyes_licensed", "gdelt_gkg"]
    records: list[dict[str, Any]] = Field(min_length=1, max_length=200)


class FactImport(BaseModel):
    records: list[dict[str, Any]] = Field(min_length=1, max_length=1000)


@router.post("/daily")
def daily(request: DailyRequest):
    """One request per exchange per batch, not one per company."""
    from datetime import datetime
    import hashlib
    try:
        tickers = list(dict.fromkeys(p.ticker_check(t) for t in request.tickers))
        store = p.Store()
        results = []
        for source, url in [("twse", p.TWSE), ("tpex", p.TPEX)]:
            window = datetime.now(p.TZ).date().isoformat()
            try:
                raw = p.get_bytes(url)
                sha = hashlib.sha256(raw).hexdigest()
            except Exception as exc:
                for ticker in tickers:
                    results.append(p.coverage(store,ticker,source,window,"failed",0,type(exc).__name__))
                continue
            for ticker in tickers:
                try:
                    rows = p.daily_rows(raw,source,ticker)
                    store.put("events",rows)
                    results.append(p.coverage(store,ticker,source,window,"snapshot_only",len(rows),
                                              "Daily snapshot; not a complete historical window.",sha))
                except Exception as exc:
                    results.append(p.coverage(store,ticker,source,window,"failed",0,type(exc).__name__,sha))
        return {"results": results}
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from exc


@router.post("/companies/{ticker}/backfill/{month}")
def backfill(ticker: str, month: str):
    try:
        return p.backfill_month(p.Store(),ticker,month)
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from exc


@router.post("/companies/{ticker}/cna")
def cna(ticker: str, request: NewsRequest):
    try:
        p.ticker_check(ticker)
        return p.refresh_cna(p.Store(),ticker,request.aliases)
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from exc


@router.post("/news/import")
def import_news(request: NewsImport):
    try:
        return {"observations_written":p.ingest_news(p.Store(),request.source,request.records)}
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(422,str(exc)) from exc


@router.post("/xbrl/first-filings/import")
def import_facts(request: FactImport):
    try:
        return {"facts_written":p.ingest_facts(p.Store(),request.records)}
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(422,str(exc)) from exc


@router.get("/companies/{ticker}/features")
def features(ticker: str, cutoff: str, months: int = Query(24,ge=1,le=60)):
    try:
        return p.build_features(p.Store(),ticker,cutoff,months)
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from exc


@router.get("/companies/{ticker}/coverage")
def coverage(ticker: str):
    try:
        return {"ticker":ticker,"coverage":p.Store().read("coverage",ticker)}
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from exc


@router.get("/companies/{ticker}/events")
def events(ticker: str, cutoff: str, limit: int = Query(100,ge=1,le=1000)):
    try:
        upper = p.aware(cutoff)
        rows = [x for x in p.Store().read("events",ticker) if p.aware(x["published_at"])<=upper]
        rows.sort(key=lambda x:(x["published_at"],x["id"]),reverse=True)
        # No redistribution of licensed bodies by default, even on the research endpoint.
        return {"ticker":ticker,"total":len(rows),"rows":[{k:v for k,v in x.items() if k not in {"raw","text"}} for x in rows[:limit]]}
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from exc
