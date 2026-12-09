from fastapi import APIRouter, HTTPException
import re
from app.services.news_rf7_dashboard import dashboard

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
