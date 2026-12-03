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
            {"event_date":"2026-10-12","title":"2026 年第 3 季自結合併損益","category":"financial_outlook",
             "text":"第三季合併營業額約 2,436.54 億元，較第二季增加 33.2%。",
             "reference_url":"https://www.tenmz.com/stocks/6505/announcements"},
            {"event_date":"2026-10-12","title":"2026 年 9 月合併營業額","category":"revenue_or_orders",
             "text":"9 月營收 869.28 億元，年增 65.59%；前九月累計營收 5,886.27 億元，年增 22.03%。",
             "reference_url":"https://tw.finance.yahoo.com/quote/6505.TW/announcement"},
            {"event_date":"2026-09-29","title":"擬投資成立台塑中華先進化學股份有限公司","category":"ma_or_investment",
             "text":"公司公告擬參與投資成立台塑中華先進化學股份有限公司；詳細投資條件以原公告為準。"},
            {"event_date":"2026-11-27","title":"受邀參加國票證券法人座談會","category":"investor_conference",
             "text":"預定於 11 月 30 日 14:30 參加國票證券座談會，說明近期營運。",
             "reference_url":"https://www.moneydj.com/KMDJ/news/newsviewer.aspx?a=73d4c8e2-89d0-42fb-9dc2-90acd2aa04c6"},
        ],
        "investor_conferences": [
            {"conference_date":"2026-11-30","title":"國票證券法人座談會","text":"14:30；說明近期營運概況。",
             "reference_url":"https://www.moneydj.com/KMDJ/news/newsviewer.aspx?a=73d4c8e2-89d0-42fb-9dc2-90acd2aa04c6",
             "presentation_index":"https://finmoconf.diveinvest.net/presentation/6b09595b5daeae5fa81d3b93"},
            {"conference_date":"2026-09-16","title":"永豐金證券第三季產業高峰論壇","text":"15:40；2026 年 9 月 15 日公告受邀參加。",
             "reference_url":"https://www.moneydj.com/KMDJ/news/newsviewer.aspx?a=bdef6b43-07fd-417f-b9c5-24115a69e38a"},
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
        definitions=[("revenue","營業收入","千元"),("net_income","繼續營業單位淨利","千元"),
            ("operating_cash_flow","營業現金流","千元"),("revenue_growth_yoy","營收年增率","%"),
            ("gross_margin","毛利率","%"),("net_margin","繼續營業淨利率","%"),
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
                for r in sorted(official[k],key=lambda x:x.get("event_date") or x.get("conference_date"),reverse=True)]
    if len(card["investor_conferences"])>=2:
        from text_comparison import compare_texts
        prior,current=sorted(card["investor_conferences"],key=lambda r:r["conference_date"])[-2:]
        texts=[r["title"]+"。"+r["text"] for r in (prior,current)]
        card["announcement_comparison"]={**compare_texts(*texts),"periods":[prior["conference_date"],current["conference_date"]],
            "texts":texts,"sources":[prior.get("reference_url"),current.get("reference_url")],"scope":"兩場法說會公告摘要比較"}
    return card


def archived_news(ticker):
    if ticker != "6505":
        return []
    from cofacts_screening import screen
    rows = [
        {"title":"台塑四寶第三季獲利增加，台塑化獲利創高","lead":"煉油產能利用率及產品銷量回升，外銷油品價差擴大。",
         "published_at":"2026-10-12","url":"https://www.cna.com.tw/news/afe/202610120197.aspx"},
        {"title":"台塑四寶十月合計營收 1639 億元","lead":"台塑化因煉油設備定檢，產量減少，十月營收較九月下降。",
         "published_at":"2026-11-06","url":"https://www.cna.com.tw/news/afe/202611060177.aspx"},
        {"title":"台塑化公布 11 月 23 日油價維持不變","lead":"汽油與柴油價格維持原價，已連續十週未調整。",
         "published_at":"2026-11-22","url":"https://www.cna.com.tw/news/ahel/202611220086.aspx"},
    ]
    for row in rows:
        row.update(source="中央通訊社",content_scope="歷史新聞摘要")
        try:
            row["model_result"]=screen(row["title"]+"\n"+row["lead"])
        except (OSError,ValueError):
            row["model_result"]={"status":"unavailable"}
    return rows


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
                "source_scope":"歷史公告索引","text":r.get("text"),"reference_url":r.get("reference_url"),"presentation_index":r.get("presentation_index")} for r in card[archive_key]],"archive_used":True}
    if not (result.get("news") or {}).get("articles"):
        articles=archived_news(str(job["ticker"]))
        if articles:
            result["news"]={**(result.get("news") or {}),"articles":articles,"archive_used":True,"source":"中央通訊社"}
    if card["annual_scores"]:
        result["historical_financial"]={"company_name":card["company_name"],"scores":card["annual_scores"]}
    return result
