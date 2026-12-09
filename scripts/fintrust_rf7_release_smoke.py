"""Read-only live checks for the RF7 UI and batch-score API."""
import argparse,json
from datetime import datetime,timedelta,timezone
from urllib.request import Request,urlopen
from urllib.error import HTTPError

def get(base,path,body=None):
    req=Request(base.rstrip("/")+path,data=json.dumps(body).encode() if body is not None else None,headers={"Content-Type":"application/json"})
    with urlopen(req,timeout=30) as res:return res.read(4_000_000).decode()

def main():
    parser=argparse.ArgumentParser();parser.add_argument("--base",required=True);a=parser.parse_args()
    home=get(a.base,"/")
    assert 'href="analysis.html" class="ft-circle-link"' not in home
    assert 'financial-risk-forecast.html' in home
    assert '["integrated","analysis.html","nav.newsVerification"]' not in get(a.base,"/ft-site.js")
    assert "ft-forecast-follow" in get(a.base,"/financial-risk-forecast.html")
    assert "ft-rf7-sources" in get(a.base,"/ft-news-rf7.js")
    assert "我的風險追蹤儀表板" in get(a.base,"/member.html")
    assert "FTWatchlistRisk" in get(a.base,"/ft-member-risk.js")
    assert "ft-news-rf7" not in get(a.base,"/financial-audit.html")
    d=datetime.now(timezone(timedelta(hours=8)));q=d.year*4+(d.month-1)//3+1;period=f"{q//4}Q{q%4+1}"
    single=json.loads(get(a.base,f"/api/financial/news-rf7/companies/2330/{period}"))
    batch=json.loads(get(a.base,"/api/financial/news-rf7/watchlist",{"tickers":["2330"],"period":period}))
    assert single["success"] and batch["success"]
    x=single["data"];y=batch["data"]["items"][0]
    assert x["ticker"]==y["ticker"]=="2330" and x["period"]==y["period"]==period
    assert x["status"]==y["status"] and x["status"] in ("available","unavailable")
    if x["status"]=="available":assert abs(x["display_score"]-y["display_score"])<1e-8
    else:assert "display_score" not in x and "display_score" not in y
    print("PASS RF7 routes, separate pages, provenance and score consistency:",x["status"])
if __name__=="__main__":main()
