from fastapi import APIRouter, HTTPException
import re
from app.services.news_rf7_dashboard import dashboard, watchlist_scores
from pydantic import BaseModel, Field

router=APIRouter(prefix="/api/v1/financial/news-rf7",tags=["news-rf7"])

@router.get("/companies/{ticker}/{period}")
def company_news_risk(ticker:str,period:str):
    if not re.fullmatch(r"\d{4,6}",ticker) or not re.fullmatch(r"20\d{2}Q[1-4]",period):
        raise HTTPException(422,"Invalid ticker or period")
    try:
        return dashboard(ticker,period)
    except (OSError,ValueError,RuntimeError,KeyError,TypeError,ImportError):
        return {"ticker":ticker,"period":period,"status":"unavailable","reason":"model_or_snapshot_unavailable",
                "research_status":"pilot"}

class WatchlistRequest(BaseModel):
    tickers: list[str] = Field(min_length=1,max_length=50)
    period: str

@router.post("/watchlist")
def news_risk_watchlist(request:WatchlistRequest):
    if not re.fullmatch(r"20\d{2}Q[1-4]",request.period) or any(not re.fullmatch(r"\d{4,6}",t) for t in request.tickers):
        raise HTTPException(422,"Invalid ticker or period")
    try:
        return watchlist_scores(request.tickers,request.period)
    except (OSError,ValueError,RuntimeError,KeyError,TypeError,ImportError):
        return {"period":request.period,"items":[{"ticker":t,"period":request.period,"status":"unavailable","reason":"model_or_snapshot_unavailable"} for t in dict.fromkeys(request.tickers)]}
