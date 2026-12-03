"""Source-backed historical fallback. Never substitutes a different period or invents results."""
from functools import lru_cache
from pathlib import Path
import json
import math
import copy

ROOT = Path(__file__).resolve().parent
TWSE_6505 = "https://wwwc.twse.com.tw/IIH2/zh/company/information.html?code=6505"
# Published announcements checked against the TWSE company disclosure listing.
# Titles are concise paraphrases; dates are announcement dates, not meeting dates.
OFFICIAL = {
    "6505": {
        "company_name": "台塑化",
        "material_events": [
            {"event_date":"2026-10-12","title":"2026 年第 3 季自結合併損益公告","category":"financial_outlook"},
            {"event_date":"2026-10-12","title":"2026 年 9 月合併營業額公告","category":"revenue_or_orders"},
            {"event_date":"2026-09-29","title":"擬投資成立台塑中華先進化學股份有限公司","category":"ma_or_investment"},
            {"event_date":"2026-09-24","title":"取得其他固定資產公告","category":"ma_or_investment"},
        ],
        "investor_conferences": [
            {"conference_date":"2026-09-15","title":"2026 年 9 月法人說明會簡報公告"},
            {"conference_date":"2026-09-15","title":"受邀參加永豐金證券第三季產業高峰論壇"},
            {"conference_date":"2026-06-03","title":"2026 年 6 月法人說明會簡報公告"},
            {"conference_date":"2026-03-12","title":"2026 年 3 月法人說明會簡報公告"},
            {"conference_date":"2025-11-21","title":"2025 年 11 月法人說明會簡報公告"},
        ],
        "source_url": TWSE_6505,
    },
}


@lru_cache(maxsize=1)
def snapshots():
    with (ROOT/"ft-mops-data.json").open(encoding="utf-8") as f:
        return json.load(f)["industries"]


def number(x):
    return x if isinstance(x,(int,float)) and not isinstance(x,bool) and math.isfinite(x) else None


def ratio(a,b):
    a,b=number(a),number(b)
    return 100*a/b if a is not None and b not in (None,0) else None


def historical_card(ticker):
    card={"ticker":ticker,"company_name":None,"key_metrics":[],"material_events":[],
          "investor_conferences":[],"sources":[],"annual_scores":[]}
    for industry,companies in snapshots().items():
        co=companies.get(ticker)
        if not co:
            continue
        card.update(company_name=co.get("short") or co["name"],subindustry=industry)
        def metrics(rec):
            raw=rec.get("raw_kNTD") or {}
            sales,cogs=number(raw.get("Sales_t")),number(raw.get("COGS_t"))
            gross=sales-cogs if sales is not None and cogs is not None else None
            old=number(raw.get("Sales_p"))
            return {
                "revenue":number(sales),"net_income":number(raw.get("NIc_t")),
                "operating_cash_flow":number(raw.get("CFO_t")),
                "revenue_growth_yoy":ratio(sales-old,abs(old)) if sales is not None and old is not None else None,
                "gross_margin":ratio(gross,sales),"net_margin":ratio(raw.get("NIc_t"),sales),
                "debt_ratio":ratio(raw.get("TL_t"),raw.get("TA_t")),
                "current_ratio":ratio(raw.get("CA_t"),raw.get("CL_t")),
            }
        definitions=[("revenue","營業收入","千元"),("net_income","本期淨利","千元"),
            ("operating_cash_flow","營業現金流","千元"),("revenue_growth_yoy","營收年增率","%"),
            ("gross_margin","毛利率","%"),("net_margin","淨利率","%"),
            ("debt_ratio","負債比率","%"),("current_ratio","流動比率","%")]
        values={y:metrics(r) for y,r in co["years"].items()}
        for code,label,unit in definitions:
            points={y+"FY":v[code] for y,v in values.items() if v[code] is not None}
            if points:
                card["key_metrics"].append({"code":code,"label":label,"unit":unit,"period_values":points,
                    "source_name":"MOPS 歷史合併財報"})
        for y,r in sorted(co["years"].items()):
            b,d=r.get("beneish") or {},r.get("dechow") or {}
            card["annual_scores"].append({"period":y+"Q4","m_score":number(b.get("M_score")),"f_score":number(d.get("F_score"))})
            card["sources"].append({"period":y+"FY","source_name":r.get("source_file") or "MOPS 合併財報",
                "source_url":"https://mops.twse.com.tw/","status":"歷史財報"})
        break
    official=OFFICIAL.get(ticker)
    if official:
        card["company_name"]=card["company_name"] or official["company_name"]
        for k in ("material_events","investor_conferences"):
            card[k]=[{**r,"source_url":official["source_url"],"source_name":"臺灣證券交易所",
                "status":"archived","document_extract_status":"metadata_only","source_scope":"歷史公告索引"}
                for r in official[k]]
    return card


def enrich_job(job):
    """Add historical public records only when that source has no results.
    Keep live source statuses and historical announcement dates distinguishable.
    Do not substitute historical scores into a live model inference.
    """
    if job.get("state")!="complete" or not job.get("ticker"):
        return job
    result=copy.deepcopy(job)
    card=historical_card(str(job["ticker"]))
    for key,archive_key,date_key in (("disclosures","material_events","event_date"),("conferences","investor_conferences","conference_date")):
        original=result.get(key) or {}
        if not original.get("items") and card[archive_key]:
            result[key]={**original,"items":[{"date":r[date_key],"title":r["title"],"source_url":r["source_url"],
                "source":r["source_name"],"kind":"archived_disclosure" if key=="disclosures" else "archived_conference",
                "source_scope":"歷史公告索引"} for r in card[archive_key]],"archive_used":True}
    if card["annual_scores"]:
        result["historical_financial"]={"company_name":card["company_name"],"scores":card["annual_scores"]}
    return result
