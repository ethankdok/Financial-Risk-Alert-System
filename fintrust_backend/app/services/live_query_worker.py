"""Bounded subprocess stages for on-demand public company analysis.
This worker is invoked only by the server job controller. All source URLs are fixed.
No database writes, admin refreshes, or user-supplied URL downloads occur here.
"""
from __future__ import annotations

import asyncio
import html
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

from app.models import CompanyProfile
from app.historical_analysis_models import HistoricalPeriodRecord
from app.services.historical_metrics import calculate_historical_metrics
from app.services.robust_mops_inline_xbrl import RobustMopsInlineXbrlClient
from app.services.mops_inline_xbrl import MopsInlineXbrlError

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
                    "source_url": DIRECTORIES[market]}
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


async def annual_stage(data):
    company, year = data["company"], data["year"]
    profile = CompanyProfile(ticker=company["ticker"], name=company["name"],
                             subindustry="一般財務分析", aliases=[company["name"], company["ticker"]])
    # A fresh, private cache prevents stale source data and cross-job cache races.
    client = RobustMopsInlineXbrlClient(cache_enabled=False)
    try:
        period = await client.fetch_annual(profile, year - 1911)
        return period.model_dump(mode="json")
    except MopsInlineXbrlError as exc:
        return {"ticker": profile.ticker, "company_name": profile.name, "subindustry": profile.subindustry,
                "fiscal_year": year, "roc_year": year - 1911, "period": f"{year}FY",
                "status": "error", "source_url": "https://mops.twse.com.tw/",
                "warnings": ["本年度官方財報下載或解析未成功"],
                "source_diagnostic_public": getattr(exc, "source_diagnostic", None)}


def calculate_stage(data):
    records = sorted((HistoricalPeriodRecord.model_validate(row) for row in data["periods"]),
                     key=lambda row: row.fiscal_year)
    metrics = calculate_historical_metrics(records)
    index = {m.code: m for m in metrics}
    # The established eight representative dimensions; preserve missing values.
    definitions = [
        ("成長性", "營收年增率", "revenue_growth_yoy"),
        ("獲利能力", "營業利益率", "operating_margin"),
        ("研發與創新", "研發費用率", "rd_intensity"),
        ("營運效率", "存貨與營收成長差距", "inventory_revenue_gap"),
        ("現金流品質", "自由現金流", "free_cash_flow"),
        ("財務結構", "負債比率", "debt_ratio"),
        ("盈餘品質", "現金轉換比率", "cash_conversion_ratio"),
        ("投入轉化效率", "研發費用與營收成長差距", "rd_revenue_growth_gap"),
    ]
    for code, lhs, rhs in [
        ("inventory_revenue_gap", "inventory_growth_yoy", "revenue_growth_yoy"),
        ("rd_revenue_growth_gap", "rd_expense_growth_yoy", "revenue_growth_yoy"),
    ]:
        a, b = index[lhs], index[rhs]
        values = {p: round(v - b.period_values[p], 4) for p, v in a.period_values.items() if p in b.period_values}
        index[code] = {"period_values": values, "unit": "百分點", "formula": a.label + "－" + b.label}
    eight = []
    for dimension, label, code in definitions:
        value = index[code]
        row = value if isinstance(value, dict) else value.model_dump(mode="json")
        eight.append({"dimension": dimension, "label": label, "code": code, "unit": row["unit"],
                      "formula": row["formula"], "period_values": row["period_values"]})
    return {"eight_features": eight, "trend_metrics": [m.model_dump(mode="json") for m in metrics],
            "available_years": sum(r.status == "available" for r in records),
            "period_basis": "年度合併財報（Q4）",
            "literature_models": {"beneish": "requires_verified_complete_inputs",
                                  "dechow": "requires_verified_complete_inputs"},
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


async def run(stage, data):
    if stage == "company":
        return await company_stage(data)
    if stage == "download":
        return await annual_stage(data)
    if stage == "calculate":
        return calculate_stage(data)
    if stage == "news":
        return await news_stage(data)
    if stage == "screen":
        return screen_stage(data)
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
