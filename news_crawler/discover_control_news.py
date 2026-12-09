#!/usr/bin/env python3
# coding: utf-8
"""FinTrust 192 controls: discover historical public news, with strict date evidence.

Stage 1 only: locate candidate news URLs. Google News RSS links are discovery
links, not automatically valid publisher fulltext. Results MUST be reviewed.
No captchas/paywall bypass and no claims of verified article fulltext.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import email.utils
import html
import json
import re
import time
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from urllib.parse import urlencode, urlparse
from urllib.robotparser import RobotFileParser

import requests

RSS_ENDPOINT = "https://news.google.com/rss/search"
USER_AGENT = "FinTrustAcademicNewsResearch/1.0 (public-RSS-only)"
# These short words often denote brands, ordinary words or unrelated people.
AMBIGUOUS_NAMES = {"三星", "信義", "全國", "花王", "春雨", "春源", "中視", "大華", "三顧", "遠見", "鼎基", "卓越"}
CANDIDATE_COLUMNS = [
    "ticker", "alias", "prediction_cutoff", "lookback_start", "target_quarter",
    "rss_title", "rss_published_utc", "rss_published_tw", "publisher",
    "rss_url", "publisher_url", "url_status", "title_alias_match",
    "ticker_mentioned", "candidate_quality", "source_query", "collected_utc"
]
STATUS_COLUMNS = [
    "ticker", "alias", "prediction_cutoff", "lookback_start",
    "query", "http_status", "rss_items", "candidates_accepted", "status", "error"
]
CRAWL_HEADERS = ["公司", "公司代碼", "發布日期", "事件季度", "標題", "文件摘要", "原始新聞網址（可爬蟲）"]

def parse_date(s):
    for fmt in ("%Y/%m/%d", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(s.strip(), fmt).date()
        except (ValueError, AttributeError):
            continue
    raise ValueError(f"Unrecognized date: {s!r}")

def quarter(d):
    return f"{d.year}Q{(d.month-1)//3+1}"

def write_csv(path, columns, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)

def manifest(path):
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    if any(not {"ticker", "alias", "prediction_cutoff"}.issubset(r) for r in rows):
        raise ValueError("Manifest requires ticker,alias,prediction_cutoff columns")
    out = []
    for r in rows:
        code, alias = r["ticker"].strip(), r["alias"].strip()
        if not re.fullmatch(r"\d{4}", code) or not alias:
            raise ValueError(f"Invalid company: {r}")
        cutoff = parse_date(r["prediction_cutoff"])
        out.append({"ticker": code, "alias": alias, "cutoff": cutoff,
                    "start": cutoff - dt.timedelta(days=730)})
    if len({x["ticker"] for x in out}) != len(out):
        raise ValueError("Duplicate company codes")
    return out

def make_query(company):
    # Keep identical discovery policy for all controls. Never append Y labels.
    safe_alias = company["alias"].replace('"', "")
    start = company["start"].isoformat()
    end_exclusive = (company["cutoff"] + dt.timedelta(days=1)).isoformat()
    return f'"{safe_alias}" after:{start} before:{end_exclusive}'

def clean_text(s):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]*>", " ", html.unescape(s or ""))).strip()

class RSSFetcher:
    def __init__(self, timeout=15.0, delay=4.0):
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT, "Accept-Language": "zh-TW,zh;q=0.9"})
        self.timeout, self.delay = timeout, max(delay, 2.0)
        self.last = 0
        self.robots = None
        self.robots_status = "NOT_CHECKED"

    def permitted(self, target):
        if self.robots_status == "NOT_CHECKED":
            try:
                r = self.session.get("https://news.google.com/robots.txt", timeout=min(self.timeout, 10))
                if r.status_code == 404:
                    self.robots_status = "NO_RULES"
                elif r.status_code == 200:
                    rp = RobotFileParser()
                    rp.parse(r.text.splitlines())
                    self.robots = rp
                    self.robots_status = "RULES_LOADED"
                else:
                    self.robots_status = "UNVERIFIED_ROBOTS"
            except requests.RequestException:
                self.robots_status = "UNVERIFIED_ROBOTS"
        if self.robots_status == "UNVERIFIED_ROBOTS":
            return False
        return self.robots is None or self.robots.can_fetch(USER_AGENT, target)

    def fetch(self, query):
        params = {"q": query, "hl": "zh-TW", "gl": "TW", "ceid": "TW:zh-Hant"}
        url = RSS_ENDPOINT + "?" + urlencode(params)
        if not self.permitted(url):
            return None, "ROBOTS_DISALLOWED_OR_UNKNOWN", "RSS source policy disallows/unknown"
        gap = self.delay - (time.monotonic() - self.last)
        if gap > 0:
            time.sleep(gap)
        try:
            r = self.session.get(url, timeout=self.timeout, allow_redirects=True)
            self.last = time.monotonic()
            if r.status_code == 429:
                return None, "RATE_LIMITED", "HTTP 429"
            if r.status_code != 200:
                return None, f"HTTP_{r.status_code}", f"HTTP {r.status_code}"
            if len(r.content) > 2_000_000:
                return None, "FEED_OVERSIZED", "RSS too large"
            root = ET.fromstring(r.content)
            return root.findall(".//channel/item"), "OK", ""
        except (requests.RequestException, ET.ParseError) as e:
            self.last = time.monotonic()
            return None, "REQUEST_OR_XML_ERROR", str(e)[:250]

def dated_items(xml_items, company, query, collected):
    rows=[]
    for item in xml_items:
        title = clean_text(item.findtext("title", ""))
        desc = clean_text(item.findtext("description", ""))
        raw_url = (item.findtext("link") or "").strip()
        pub = (item.findtext("pubDate") or "").strip()
        source = item.find("source")
        publisher = clean_text(source.text if source is not None else "")
        if not title or not raw_url or not pub:
            continue
        try:
            when = email.utils.parsedate_to_datetime(pub)
            if when.tzinfo is None:
                when = when.replace(tzinfo=dt.timezone.utc)
            local = when.astimezone(dt.timezone(dt.timedelta(hours=8)))
            local_date = local.date()
        except (ValueError, TypeError, OverflowError):
            continue
        if not company["start"] <= local_date <= company["cutoff"]:
            continue
        alias = company["alias"]
        code = company["ticker"]
        title_match = alias.casefold() in title.casefold()
        code_match = bool(re.search(r"(?<!\d)"+re.escape(code)+r"(?!\d)", title+" "+desc))
        if not title_match and not code_match:
            continue
        if alias in AMBIGUOUS_NAMES and not code_match:
            # These are candidate hits but not reliable company associations.
            quality = "AMBIGUOUS_COMPANY_NEEDS_TICKER_OR_HUMAN_REVIEW"
        else:
            quality = "MATCH_UNVERIFIED"
        u = urlparse(raw_url)
        direct = u.scheme in ("http","https") and u.netloc and not u.hostname.endswith(".google.com") and u.hostname != "news.google.com"
        rows.append({
            "ticker":code,"alias":alias,"prediction_cutoff":company["cutoff"].isoformat(),
            "lookback_start":company["start"].isoformat(),"target_quarter":quarter(company["cutoff"]+dt.timedelta(days=1)),
            "rss_title":title,"rss_published_utc":when.isoformat(),
            "rss_published_tw":local.isoformat(),"publisher":publisher,
            "rss_url":raw_url, "publisher_url":raw_url if direct else "",
            "url_status":"DIRECT_PUBLISHER_CANDIDATE" if direct else "GOOGLE_NEWS_LINK_REQUIRES_RESOLUTION",
            "title_alias_match":int(title_match),"ticker_mentioned":int(code_match),
            "candidate_quality":quality,"source_query":query,"collected_utc":collected
        })
    return rows

def main():
    parser=argparse.ArgumentParser(description="Find historic news for 192 FinTrust comparison companies")
    parser.add_argument("--manifest",type=Path,required=True)
    parser.add_argument("--out",type=Path,default=Path("news_crawler/control_discovery"))
    parser.add_argument("--start-index",type=int,default=0)
    parser.add_argument("--limit-companies",type=int,default=0,help="0 for all remaining companies")
    parser.add_argument("--delay",type=float,default=4.0)
    parser.add_argument("--timeout",type=float,default=15.0)
    parser.add_argument("--max-per-company",type=int,default=50)
    args=parser.parse_args()
    comps=manifest(args.manifest)
    selected=comps[max(0,args.start_index):]
    if args.limit_companies: selected=selected[:args.limit_companies]
    args.out.mkdir(parents=True,exist_ok=True)
    fetcher=RSSFetcher(delay=args.delay, timeout=args.timeout)
    all_candidates=[]; statuses=[]; seen=set()
    for i,c in enumerate(selected,1):
        query=make_query(c)
        results,status,error=fetcher.fetch(query)
        collected=dt.datetime.now(dt.timezone.utc).isoformat()
        items=results or []
        accepted=[]
        if status=="OK":
            accepted=dated_items(items,c,query,collected)
            accepted.sort(key=lambda r:(r["rss_published_tw"],r["rss_title"]),reverse=True)
            accepted=accepted[:max(1,args.max_per_company)]
        for row in accepted:
            key=(row["ticker"],row["rss_url"])
            if key not in seen:
                seen.add(key)
                all_candidates.append(row)
        statuses.append({"ticker":c["ticker"],"alias":c["alias"],
            "prediction_cutoff":c["cutoff"].isoformat(),"lookback_start":c["start"].isoformat(),
            "query":query,"http_status":"200" if status=="OK" else "",
            "rss_items":len(items),"candidates_accepted":len(accepted),
            "status":status if status!="OK" else ("NO_HISTORICAL_MATCH" if not accepted else "CANDIDATES_UNVERIFIED"),
            "error":error})
        # Persist partial results so interruption never fabricates complete coverage.
        write_csv(args.out/"control_news_discovery.csv",CANDIDATE_COLUMNS,all_candidates)
        write_csv(args.out/"control_discovery_status.csv",STATUS_COLUMNS,statuses)
        print(f"{i}/{len(selected)} {c['ticker']} {c['alias']} {status} rss={len(items)} candidates={len(accepted)}",flush=True)
        if status in ("RATE_LIMITED","ROBOTS_DISALLOWED_OR_UNKNOWN"):
            # No retry storms. Record remaining companies as not queried.
            for x in selected[i:]:
                statuses.append({"ticker":x["ticker"],"alias":x["alias"],
                    "prediction_cutoff":x["cutoff"].isoformat(),"lookback_start":x["start"].isoformat(),
                    "query":make_query(x),"http_status":"","rss_items":0,"candidates_accepted":0,
                    "status":"NOT_QUERIED_AFTER_SOURCE_LIMIT","error":"Provider limits or robots policy"})
            break
    write_csv(args.out/"control_news_discovery.csv",CANDIDATE_COLUMNS,all_candidates)
    write_csv(args.out/"control_discovery_status.csv",STATUS_COLUMNS,statuses)
    # Only verified direct publisher URLs may be handed to the fulltext crawler.
    ready=[]
    for r in all_candidates:
        if r["publisher_url"] and r["candidate_quality"]=="MATCH_UNVERIFIED":
            date=dt.datetime.fromisoformat(r["rss_published_tw"]).date()
            ready.append({"公司":r["alias"],"公司代碼":r["ticker"],"發布日期":date.isoformat().replace("-","/"),
                "事件季度":quarter(date),"標題":r["rss_title"],"文件摘要":"",
                "原始新聞網址（可爬蟲）":r["publisher_url"]})
    write_csv(args.out/"publisher_fulltext_queue.csv",CRAWL_HEADERS,ready)
    counter=Counter(r["status"] for r in statuses)
    report={"manifest_total":len(comps),"attempted_or_marked":len(statuses),"candidate_news_rows":len(all_candidates),
            "companies_with_candidates":len({r["ticker"] for r in all_candidates}),
            "direct_publisher_urls_ready_for_crawler":len(ready),
            "note":"RSS links may require manual source resolution; absence of RSS results is NOT no news; Y=0 is provisional",
            "status_counts":dict(counter)}
    (args.out/"discovery_summary.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps(report,ensure_ascii=False,indent=2))

if __name__=="__main__":
    main()
