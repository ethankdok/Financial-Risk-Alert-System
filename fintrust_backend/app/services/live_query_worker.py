"""Bounded subprocess stages for on-demand public company analysis.
This worker is invoked only by the server job controller. All source URLs are fixed.
No database writes, admin refreshes, or user-supplied URL downloads occur here.
"""
from __future__ import annotations

import asyncio
import html
import math
import os
import threading
import tempfile
import json
import re
import sys
import unicodedata
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlparse

import httpx

CASES_ROOT = Path(os.getenv("FINTRUST_CASES_RUNTIME", str(Path(__file__).resolve().parents[2] / "cases_runtime")))
def cases_modules():
    if not (CASES_ROOT / "financials.py").is_file():
        raise RuntimeError("FinTrust Cases runtime is not installed")
    sys.path.insert(0, str(CASES_ROOT))
    import pipeline as P
    import fetcher as D
    import financials as F
    # Extend the original exact-alias parser for the existing R&D dimension.
    # Do not modify the original Beneish, Dechow, TTM or absent-line policy.
    F.FLOW.setdefault("rd_expense", ["ResearchAndDevelopmentExpenses", "ResearchAndDevelopmentExpense", "ResearchAndDevelopmentCosts"])
    return P, D, F

DIRECTORIES = {
    "上市": "https://openapi.twse.com.tw/v1/opendata/t187ap03_L",
    "上櫃": "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap03_O",
}
NEWS_FEED = "https://feeds.feedburner.com/rsscna/finance"
NEWS_SOURCE = "中央通訊社"
NEWS_POLICY = "https://www.cna.com.tw/about/rss.aspx"


def clean(value):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]*>", " ", str(value or "")))).strip()


def canon(value):
    return unicodedata.normalize("NFKC", str(value or "")).casefold()


async def fetch_bytes(url, max_bytes, redirects=False):
    async with httpx.AsyncClient(timeout=httpx.Timeout(15.0, connect=8.0), follow_redirects=redirects) as client:
        async with client.stream("GET", url, headers={"User-Agent": "FinTrust academic research/1.0"}) as response:
            response.raise_for_status()
            output = bytearray()
            async for chunk in response.aiter_bytes():
                output.extend(chunk)
                if len(output) > max_bytes:
                    raise ValueError("Source response exceeds bounded size")
            return bytes(output)


def find_company(rows, ticker, market):
    for row in rows:
        code = str(row.get("公司代號") or row.get("SecuritiesCompanyCode") or "").strip()
        if code != ticker:
            continue
        name = str(row.get("公司簡稱") or row.get("CompanyAbbreviation") or row.get("公司名稱") or "").strip()
        full = str(row.get("公司名稱") or row.get("CompanyName") or name).strip()
        if name:
            return {"ticker": ticker, "name": name[:100], "full_name": full[:140], "market": market,
                    "industry_code": str(row.get("產業別") or row.get("SecuritiesIndustryCode") or "")[:40],
                    "source_url": DIRECTORIES[market],
                    "tax_id": re.sub(r"\D", "", str(row.get("營利事業統一編號") or row.get("統一編號") or row.get("UnifiedBusinessNo") or ""))}
    return None


async def company_stage(data):
    errors = []
    for market, url in DIRECTORIES.items():
        try:
            rows = json.loads((await fetch_bytes(url, 5_000_000)).decode("utf-8-sig"))
            if not isinstance(rows, list) or len(rows) < 100:
                raise ValueError("Unexpected directory shape")
            found = find_company(rows, data["ticker"], market)
            if found:
                return found
        except (ValueError, httpx.HTTPError) as exc:
            errors.append(market)
    if errors:
        raise RuntimeError("官方公司名錄部分無法取得")
    raise ValueError("查無此上市櫃公司代號")


def quarter_stage(data):
    P, D, F = cases_modules()
    company, period = data["company"], data["period"]
    code = company["ticker"]
    tax = company.get("tax_id", "")
    ids = {code}
    if re.fullmatch(r"\d{8}", tax):
        ids.add(tax)
    y, q = period.split("Q")
    url = D.SINGLE.format(code=code, year=y, q=q, rid=P.CFG["report_ids"]["cr"])
    status, raw, actual_url, filename, error = D.fetch_single(code, period, "cr", D.Stats(1), threading.Event())
    row = {"code": code, "period": period, "scope": "cr", "source_url": url, "status": status}
    if status != "ok" or raw is None:
        return row
    if actual_url != url or not P.ix_identity(raw, code, period, tax):
        return {**row, "status": "identity_rejected"}
    # Preserve the original archive/checksum contract during this query.
    # The per-request archive is temporary; source hash and field lineage
    # survive in the durable job result. No claim of permanent raw archival.
    with tempfile.TemporaryDirectory(prefix="fintrust-cases-") as temp:
        root = Path(temp)
        P.writecsv(P.S(root, "companies.csv"), [{"code": code, "tax_id": tax}], ["code", "tax_id"])
        with P.connect(root) as db:
            digest = P.save_filing(root, db, code, period, "cr", raw, filename, actual_url)
        try:
            values, provenance, currency = F.parse(raw, period, ids)
        except ValueError:
            return {**row, "sha": digest, "status": "extraction_error"}
    if not values or not currency:
        return {**row, "sha": digest, "status": "missing_fields"}
    text_features={}
    if data.get("include_model_text"):
        from app.services.dual_model import extract_text
        text_features=extract_text(raw,filename,code,period)
    return {**row, "_model_text":text_features, "status": "available", "sha": digest, "version": "unverified",
            "currency": currency, "values": {k: float(v) for k,v in values.items() if F.finite(v)},
            "provenance": [{**p, "value": float(p["value"])} for p in provenance if F.finite(p["value"])]}


def calculate_stage(data):
    P, D, F = cases_modules()
    code, period = data["company"]["ticker"], data["period"]
    records = { (code,r["period"]): {"code": code,"period":r["period"],"scope":r["scope"],
                "currency":r["currency"],"sha":r["sha"],"version":r["version"],**r["values"]}
                for r in data["periods"] if r["status"] == "available" }
    n = P.qi(period)
    t, lt = F.annualized(records, code, n)
    p, lp = F.annualized(records, code, n-4)
    pp, lpp = F.annualized(records, code, n-8)
    if not F.compatible(t,p):
        p, lp = None, []
    if not F.compatible(p,pp):
        pp, lpp = None, []
    values = {**F.calc(t,p,pp), **F.rule_inputs(t,p)}
    def v(row,k): return F.v(row or {}, k)
    values["rd_intensity"] = F.pct(v(t,"rd_expense"),v(t,"sales"))
    values["inventory_revenue_gap"] = F.growth(v(t,"inventory"),v(p,"inventory")) - values["revenue_growth_yoy"]
    values["rd_revenue_growth_gap"] = F.growth(v(t,"rd_expense"),v(p,"rd_expense")) - values["revenue_growth_yoy"]
    clean = lambda x: float(x) if F.finite(x) else None
    values = {k: clean(v) for k,v in values.items()}
    definitions = [
        ("成長性","營收年增率","revenue_growth_yoy","%","(本期營收－去年同期營收)/|去年同期營收|×100"),
        ("獲利能力","營業利益率","operating_margin_pct","%","營業利益/營收×100"),
        ("研發與創新","研發費用率","rd_intensity","%","研發費用/營收×100"),
        ("營運效率","存貨與營收成長差距","inventory_revenue_gap","百分點","存貨年增率－營收年增率"),
        ("現金流品質","自由現金流","free_cash_flow",(t or {}).get("currency","—"),"營業現金流－|資本支出|"),
        ("財務結構","負債比率","debt_ratio_pct","%","負債/資產×100"),
        ("盈餘品質","現金轉換比率","cash_conversion_ratio","倍","營業現金流/淨利"),
        ("投入轉化效率","研發費用與營收成長差距","rd_revenue_growth_gap","百分點","研發費用年增率－營收年增率"),
    ]
    eight = [{"dimension": d,"label": label,"code": k,"value": values[k],"unit":unit,"formula":formula}
             for d,label,k,unit,formula in definitions]
    sources = {r["sha"]:r["period"] for r in lt+lp+lpp}
    return {"period": period, "basis": "annual" if n%4==3 else "TTM",
            "status": "unavailable" if t is None else "complete" if all(values[k] is not None for k in F.BENEISH+F.DECHOW) else "partial",
            "eight_features": eight, "features": values,
            "beneish": {k: values[k] for k in F.BENEISH+["M_Score"]},
            "dechow": {k: values[k] for k in F.DECHOW+["F_Score"]},
            "source_lineage": [{"sha": sha,"period": per} for sha,per in sources.items()],
            "available_periods": len(records), "period_basis": "年度合併財報" if n%4==3 else "合併季報 TTM",
            "mapping_version": F.MAP_VERSION, "absent_line_assumption": bool(P.CFG.get("assume_absent_lines_zero")),
            "jcaats": {"status": "not_connected"}}


def parse_news(raw, company):
    if b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
        raise ValueError("Unsupported RSS declaration")
    root = ET.fromstring(raw)
    if root.find("channel") is None:
        raise ValueError("Unexpected RSS format")
    names = [canon(company.get("name")), canon(company.get("full_name"))]
    names = [n for n in names if len(n) >= 2]
    ticker = company["ticker"]
    articles, seen = [], set()
    for item in root.findall("./channel/item")[:100]:
        title = clean(item.findtext("title"))[:240]
        lead = clean(item.findtext("description"))[:1000]
        url = (item.findtext("link") or "").strip()
        parsed = urlparse(url)
        if parsed.scheme != "https" or not parsed.hostname or not (
            parsed.hostname == "cna.com.tw" or parsed.hostname.endswith(".cna.com.tw")
            or parsed.hostname == "feedproxy.google.com" or parsed.hostname == "feeds.feedburner.com"
        ):
            continue
        if url in seen or not title:
            continue
        text = canon(title + " " + lead)
        if not any(n in text for n in names) and not re.search(r"(?<!\d)" + re.escape(ticker) + r"(?!\d)", text):
            continue
        date = item.findtext("pubDate")
        try:
            published = parsedate_to_datetime(date).isoformat() if date else None
        except (ValueError, TypeError):
            published = None
        seen.add(url)
        articles.append({"title": title, "lead": lead, "url": url, "published_at": published,
                         "source": NEWS_SOURCE, "content_scope": "RSS 標題與前言"})
        if len(articles) == 8:
            break
    return articles


async def news_stage(data):
    try:
        raw = await fetch_bytes(NEWS_FEED, 2_000_000, redirects=True)
        return {"status": "ok", "articles": parse_news(raw, data["company"]), "source": NEWS_SOURCE,
                "source_url": NEWS_FEED, "usage_policy": NEWS_POLICY}
    except (httpx.HTTPError, ET.ParseError, ValueError):
        return {"status": "source_unavailable", "articles": [], "source": NEWS_SOURCE,
                "source_url": NEWS_FEED, "usage_policy": NEWS_POLICY}


def screen_stage(data):
    from cofacts_screening import screen
    articles = []
    for original in data.get("articles", []):
        row = dict(original)
        try:
            row["model_result"] = screen(row["title"] + "\n" + row["lead"])
        except (OSError, ValueError):
            row["model_result"] = {"status": "unavailable"}
        articles.append(row)
    return articles


def register_verified_company(company):
    # Subprocess-local registry only. The company has already passed the official roster gate.
    from app.models import CompanyProfile
    from app.services.company_registry import register_company_profile
    return register_company_profile(CompanyProfile(ticker=company["ticker"], name=company["name"],
        subindustry=company.get("industry_code") or "一般財務分析",
        aliases=[company["ticker"],company["name"],company.get("full_name") or company["name"]]))


DAILY_DISCLOSURES = {
    "上市": "https://openapi.twse.com.tw/v1/opendata/t187ap04_L",
    "上櫃": "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap04_O",
}


async def disclosures_stage(data):
    from app.services import official_event_sources as sources
    company = data["company"]
    register_verified_company(company)
    url = DAILY_DISCLOSURES[company["market"]]
    daily, history = [], []
    daily_status, history_status = "source_unavailable", "not_attempted"
    try:
        rows = json.loads((await fetch_bytes(url, 5_000_000)).decode("utf-8-sig"))
        if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
            raise ValueError("Invalid disclosure feed")
        if rows and not any("公司代號" in r and "主旨" in r for r in rows):
            raise ValueError("Unrecognized disclosure fields")
        for item in sources.parse_twse_material_event_rows(company["ticker"], rows, max_items=12):
            d = item.model_dump(mode="json")
            daily.append({"title":d["title"],"date":sources._parse_twse_date(next(
                (str(r.get("發言日期","")) for r in rows if str(r.get("公司代號","")).strip()==company["ticker"]
                 and str(r.get("主旨","")).strip()==d["title"]), "")) or d["event_date"],
                "source_url":url,"source":"證交所" if company["market"]=="上市" else "櫃買中心",
                "text":d.get("raw_text"),"kind":"daily_disclosure","category":d["category"]})
        daily_status = "ok"
    except (httpx.HTTPError, ValueError, TypeError):
        pass
    if not data.get("mops_blocked"):
        try:
            records, status = await asyncio.to_thread(sources.check_recent_mops_material_events,
                company["ticker"], window_days=90, max_records=12,
                fetch_html=lambda ticker, year:sources.fetch_material_event_listing_html(ticker,year,timeout_seconds=7))
            history_status = status.outcome
            for item in records:
                history.append({"title":item.title,"date":item.event_date,"source_url":item.detail_url or item.source_url,
                    "source":"公開資訊觀測站","text":item.raw_text,"kind":"historical_disclosure","category":item.category})
        except Exception:
            history_status = "source_unavailable"
    seen, items = set(), []
    for row in daily+history:
        key=(row["date"],row["title"])
        if key not in seen:
            seen.add(key);items.append(row)
    return {"status":"ok" if daily_status=="ok" or history_status in {"records_found","no_records_in_window"} else "source_unavailable",
            "daily_status":daily_status,"history_status":history_status,"source_url":url,
            "items":sorted(items,key=lambda r:r.get("date") or "",reverse=True)[:16],
            "mops_blocked":bool(data.get("mops_blocked") or history_status=="source_unavailable")}


def conferences_stage(data):
    from app.services import official_event_sources as sources
    from urllib.parse import urlencode
    company = data["company"]
    register_verified_company(company)
    code=company["ticker"]
    records=[]
    # An announcement about a conference is not its presentation or transcript.
    for e in data.get("disclosures",{}).get("items",[]):
        if any(k in e["title"] for k in ("法說會","法人說明會","投資人說明會")):
            records.append({"title":e["title"],"date":e["date"],"source_url":e["source_url"],
                "source":e["source"],"text":e.get("text"),"kind":"conference_announcement"})
    query_url=sources.investor_conference_query_url(code)
    status="not_attempted"
    if not data.get("disclosures",{}).get("mops_blocked") and not data.get("mops_blocked"):
        try:
            # One bounded official listing request, never cycle through alternate URLs after refusal.
            endpoint="https://mopsov.twse.com.tw/mops/web/ajax_t100sb07_1"
            params=sources._conference_query_params(code,year=sources._current_roc_year())
            html=sources._mops_request(endpoint,params=params,timeout_seconds=8)
            if sources._is_blocked_by_source_text(sources._strip_tags(html)):
                status="source_unavailable"
            else:
                # Require explicit ticker/name in the row and a conference date.
                # Do not admit generic page-level fallback metadata as an actual event.
                for row in sources._extract_table_rows(html):
                    rowtext=str(row.get("row_text") or "")
                    if not (company["name"] in rowtext or re.search(r"(?<!\d)"+re.escape(code)+r"(?!\d)",rowtext)):
                        continue
                    if not sources._extract_first_date(rowtext) or not sources._row_looks_like_conference(row,company["name"],code):
                        continue
                    title=next((c for c in row["cells"] if any(k in c for k in ("法說","法人","說明會"))),company["name"]+" 法人說明會")
                    item=sources._record_from_conference_text(ticker=code,text=rowtext,row_html=row["row_html"],
                        source=endpoint+"?"+urlencode(params),title=title,max_items=3)
                    if item.status=="available":
                        records.append({"title":item.title,"date":item.conference_date,"source_url":item.source_url,
                            "document_url":item.document_url,"source":"公開資訊觀測站","text":item.document_text_preview,
                            "kind":"conference_listing"})
                status="ok" if any(r["kind"]=="conference_listing" for r in records) else "no_verified_rows"
        except Exception:
            status="source_unavailable"
    seen, items=set(),[]
    for row in records:
        key=(row.get("date"),row.get("title"),row.get("document_url"))
        if key not in seen:
            seen.add(key);items.append(row)
    return {"status":"ok" if items else status,"listing_status":status,"source_url":query_url,
            "items":sorted(items,key=lambda r:r.get("date") or "",reverse=True)[:12]}


async def run(stage, data):
    if stage == "company":
        return await company_stage(data)
    if stage == "download":
        return await asyncio.to_thread(quarter_stage, data)
    if stage == "calculate":
        return calculate_stage(data)
    if stage == "model":
        from app.services.dual_model import company_models
        return company_models(data["company"]["ticker"],data["period"],data["periods"],data["report_type"])
    if stage == "news":
        return await news_stage(data)
    if stage == "screen":
        return screen_stage(data)
    if stage == "disclosures":
        return await disclosures_stage(data)
    if stage == "conferences":
        return await asyncio.to_thread(conferences_stage, data)
    raise ValueError("Unsupported job stage")


def main():
    # Use separate output file: library logging can write to stdout.
    source, target = map(Path, sys.argv[1:3])
    job = json.loads(source.read_text(encoding="utf-8"))
    try:
        result = asyncio.run(run(job["stage"], job["data"]))
        value = {"ok": True, "data": result}
    except Exception as exc:
        value = {"ok": False, "error": "查詢階段未完成", "error_type": type(exc).__name__}
    target.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False), encoding="utf-8")


if __name__ == "__main__":
    main()
