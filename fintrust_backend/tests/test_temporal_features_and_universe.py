import pytest
from datetime import datetime
from app.services import temporal_text_features as t
from app.services import temporal_research_pipeline as p
from scripts.temporal_industry_universe import cohort
from scripts.temporal_backfill import quarter_cutoff


def row(day,title,source="news",key="x"):
    return {"published_at":day+"T12:00:00+08:00","title":title,"source":source,
            "event_key":key,"topics":["credit_loss"]}


def test_eight_fields_and_missing():
    empty=t.aggregate([])
    assert all(empty[k] is None for k in t.FIELDS)
    data=[row("2021-08-01","公司虧損，預估將求償"),row("2021-08-02","訂單增加",key="y")]
    result=t.aggregate(data+[data[0]], [row("2021-05-01","成長")])
    assert result["negative_news_ratio"]==0.5
    assert result["sentiment_mean"]==0
    assert result["sentiment_change"]==-1
    assert result["sentiment_volatility"]==1
    assert result["official_negative_ratio"] is None
    assert result["risk_event_count"]==2


def test_cutoff_uses_completed_quarter_and_future_excluded():
    data=[row("2021-05-01","成長",key="a"),row("2021-08-01","虧損",key="b"),
          row("2021-10-01","成長",key="future")]
    out=t.features_asof(data,datetime.fromisoformat("2021-09-30T23:59:59+08:00"))
    assert out["quarter_start"]=="2021-07-01"
    assert out["sentiment_change"]==-2
    assert out["observed_news_count"]==1


def test_full_industry_snapshot_uses_case_industry_and_cutoff():
    rows=[{"ticker":code,"name":code,"industry_code":industry,"market":market,
           "snapshot_date":"2021-09-30","source_url":"https://example.com/historical",
           "snapshot_complete":"true"} for code,industry,market in [
               ("8084","29","TPEx"),("1234","29","TWSE"),("4321","22","TWSE")]]
    result=cohort(rows,provisional=True)
    found=[s for s in result["samples"] if s["target_quarter"]=="2021Q4"]
    assert {x["ticker"] for x in found}=={"8084","1234"}
    assert {x["ticker"]:x["y"] for x in found}=={"8084":1,"1234":0}
    assert found[0]["control_reviewed"] is False
    assert result["historical_universe_complete"] is False


def test_year_listing_does_not_mark_outside_month_partial():
    markup="""<table><tr><th>發言日期</th><th>發言時間</th><th>主旨</th></tr>
    <tr><td>110/09/13</td><td>09:00:00</td><td>應收帳款公告</td></tr>
    <tr><td>110/10/13</td><td>09:00:00</td><td>公告</td></tr></table>"""
    rows,status=p.mops_rows(markup,"8084","2021-09",annual_listing=True)
    assert len(rows)==1 and status=="listing_parsed"
    assert p.mops_rows(markup,"8084","2021-09")[1]=="partial"


def test_no_future_financial_period():
    # Forecasting cutoff is before the target quarter starts.
    assert quarter_cutoff("2021Q4").date().isoformat()=="2021-09-30"
