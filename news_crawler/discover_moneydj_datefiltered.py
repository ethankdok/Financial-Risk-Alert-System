#!/usr/bin/env python3
# coding: utf-8
"""Find pre-cutoff news for controls missing from first 2-page MoneyDJ search.

Uses documented/public date-range parameters obtained by submitting MoneyDJ's
ordinary historical search form; does NOT access hidden/private endpoints.
All results remain unverified candidates until publisher fulltext is audited.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import time
from collections import Counter
from pathlib import Path
from urllib.parse import urlencode

from news_crawler.discover_moneydj_historical import (
    SearchClient, articles_from_html, d, save, OUTPUT, AUDIT, CRAWL_HEADERS, qdate
)

NEW_AUDIT=["ticker","alias","start","cutoff","query","pages_attempted","matched_articles","indexed_rows","status","error"]
ROOT="https://www.moneydj.com/KMDJ/search/list.aspx"

def filtered_index(client,alias,start,end,page=1):
    params={"_Query_":alias.replace("*","").strip(),"_QueryType_":"NW",
            "last":start.strftime("%Y/%m/%d"),"end":end.strftime("%Y/%m/%d"),
            "count":"100","index1":page}
    url=ROOT+"?"+urlencode(params)
    if not client.permitted(url):
        return None,url,"ROBOTS_DISALLOWED_OR_UNKNOWN",""
    interval=client.delay-(time.monotonic()-client.last)
    if interval>0:time.sleep(interval)
    try:
        res=client.s.get(ROOT,params=params,timeout=client.timeout,allow_redirects=True)
        client.last=time.monotonic()
        if res.status_code in (401,403,429):
            return None,url,"ACCESS_RESTRICTED",str(res.status_code)
        if res.status_code!=200:
            return None,url,"HTTP_ERROR",str(res.status_code)
        return res.text,res.url,"OK",""
    except Exception as exc:
        client.last=time.monotonic()
        return None,url,"FETCH_ERROR",str(exc)[:200]

def main():
    ap=argparse.ArgumentParser(description="Recover historical news for 84 MoneyDJ gaps")
    ap.add_argument("--cohort",type=Path,required=True)
    ap.add_argument("--coverage",type=Path,required=True)
    ap.add_argument("--out",type=Path,required=True)
    ap.add_argument("--max-pages",type=int,default=2)
    ap.add_argument("--max-per-company",type=int,default=30)
    ap.add_argument("--delay",type=float,default=3.5)
    ap.add_argument("--limit-companies",type=int,default=0)
    args=ap.parse_args()
    with args.cohort.open(encoding="utf-8-sig",newline="") as f:
        cohort=list(csv.DictReader(f))
    with args.coverage.open(encoding="utf-8-sig",newline="") as f:
        missing={r["ticker"] for r in csv.DictReader(f) if int(r["indexed_candidates"])==0}
    firms=[r for r in cohort if r["ticker"] in missing]
    if args.limit_companies>0:firms=firms[:args.limit_companies]
    print("SOURCE_GAPS",len(missing),"FIRMS_TO_CHECK",len(firms),flush=True)
    client=SearchClient(delay=args.delay)
    candidates=[];audit=[];seen=set()
    for i,firm in enumerate(firms,1):
        code,alias=firm["ticker"],firm["alias"]
        cutoff=d(firm["prediction_cutoff"])
        start=cutoff-dt.timedelta(days=730)
        matched=[];indexed=0;pages=0;status="NO_DATE_FILTER_MATCH";err=""
        visited_pages=set()
        for page in range(1,max(1,args.max_pages)+1):
            body,url,st,error=filtered_index(client,alias,start,cutoff,page)
            pages+=1
            if st!="OK":
                status=st;err=error
                break
            hits,dates=articles_from_html(body,url,alias,code,start,cutoff)
            indexed+=len(dates)
            article_urls=tuple(h["article_url"] for h in hits)
            if page>1 and article_urls in visited_pages:
                status="REPEATED_PAGE"
                break
            visited_pages.add(article_urls)
            matched.extend(hits)
            if not dates:
                status="NO_DATED_INDEX_LINKS";break
        unique={}
        for h in matched:
            unique[(h["ticker"],h["article_url"])]=h
        hits=sorted(unique.values(),key=lambda x:(x["published_date"],x["article_url"]),reverse=True)
        hits=hits[:max(1,args.max_per_company)]
        for h in hits:
            key=(h["ticker"],h["article_url"])
            if key not in seen:
                seen.add(key)
                h["quality_status"]="INDEX_DATE_FILTERED_UNVERIFIED"
                candidates.append(h)
        if hits:status="CANDIDATE_URLS_UNVERIFIED"
        audit.append({"ticker":code,"alias":alias,"start":start.isoformat(),
                      "cutoff":cutoff.isoformat(),"query":"date-windowed company short name",
                      "pages_attempted":pages,"matched_articles":len(hits),
                      "indexed_rows":indexed,"status":status,"error":err})
        save(args.out/"datefiltered_candidates.csv",OUTPUT,candidates)
        save(args.out/"datefiltered_audit.csv",NEW_AUDIT,audit)
        print(f"{i}/{len(firms)} {code} {alias} {status} matched={len(hits)}",flush=True)
        if status in ("ROBOTS_DISALLOWED_OR_UNKNOWN","ACCESS_RESTRICTED"):
            # Stop rather than trying to circumvent a provider restriction.
            break
    queue=[]
    for h in candidates:
        date=d(h["published_date"])
        queue.append({"公司":h["alias"],"公司代碼":h["ticker"],
                      "發布日期":date.strftime("%Y/%m/%d"),"事件季度":qdate(date),
                      "標題":h["article_title"],"文件摘要":"",
                      "原始新聞網址（可爬蟲）":h["article_url"]})
    save(args.out/"datefiltered_crawl_manifest.csv",CRAWL_HEADERS,queue)
    summary={"missing_companies_original":len(missing),
             "companies_searched":len(audit),
             "companies_with_recovered_urls":len({h["ticker"] for h in candidates}),
             "new_candidate_article_urls":len(candidates),
             "status_counts":dict(Counter(r["status"] for r in audit)),
             "warning":"Indexed article URLs are NOT verified full text; respect each original article publication date."}
    args.out.mkdir(parents=True,exist_ok=True)
    (args.out/"datefiltered_summary.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps(summary,ensure_ascii=False,indent=2),flush=True)

if __name__=="__main__":
    main()
