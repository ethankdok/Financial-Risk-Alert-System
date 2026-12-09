#!/usr/bin/env python3
# coding: utf-8
"""Find historical company-news *article links* from the public MoneyDJ search index.

Always check the site's robots rules, throttle requests, validate item dates and
company matching. Search-index HTML is NOT a news article. Do not fabricate
zero-news when results are missing or the search is blocked.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import re
import time
from pathlib import Path
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup

BASE="https://www.moneydj.com"
SEARCH=BASE+"/KMDJ/search/list.aspx"
HEADERS={"User-Agent":"FinTrustAcademicResearch/1.0 (public-research-index-only)","Accept-Language":"zh-TW,zh;q=0.9"}
OUTPUT=["ticker","alias","prediction_cutoff","lookback_start","published_date",
        "article_title","article_url","index_url","source","quality_status"]
AUDIT=["ticker","alias","start","cutoff","pages_attempted","index_hits","eligible_hits","status","last_error"]
CRAWL_HEADERS=["公司","公司代碼","發布日期","事件季度","標題","文件摘要","原始新聞網址（可爬蟲）"]
DATE_RE=re.compile(r"(?<!\d)(20\d{2})[-/](\d{2})[-/](\d{2})(?:\s+(\d{2}):(\d{2}))?")
ARTICLE_RE=re.compile(r"/news/newsviewer\.aspx",re.I)

def d(s):
    for fmt in ("%Y/%m/%d","%Y-%m-%d"):
        try:return dt.datetime.strptime(s,fmt).date()
        except ValueError:pass
    raise ValueError("Invalid date "+str(s))

def qdate(t):
    return f"{t.year}Q{(t.month-1)//3+1}"

def save(path,fields,rows):
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=fields,extrasaction="ignore");w.writeheader();w.writerows(rows)

class SearchClient:
    def __init__(self,delay=3.0,timeout=15):
        self.s=requests.Session();self.s.headers.update(HEADERS)
        self.last=0
        self.delay=max(2.5,delay)
        self.timeout=timeout
        self.robot_status="NOT_CHECKED"
        self.rp=None
    def permitted(self,url):
        if self.robot_status=="NOT_CHECKED":
            try:
                r=self.s.get(BASE+"/robots.txt",timeout=min(10,self.timeout))
                if r.status_code==404:
                    self.robot_status="NO_ROBOTS"
                elif r.status_code==200:
                    self.rp=RobotFileParser()
                    self.rp.parse(r.text.splitlines())
                    self.robot_status="RULES"
                else:self.robot_status="ROBOTS_UNKNOWN"
            except requests.RequestException:
                self.robot_status="ROBOTS_UNKNOWN"
        if self.robot_status=="ROBOTS_UNKNOWN":return False
        return self.rp is None or self.rp.can_fetch(HEADERS["User-Agent"],url)
    def get(self,alias,page=1):
        safe_alias=alias.replace("*","").strip()
        params={"_QueryType_":"NW","_Query_":safe_alias,"index1":page}
        req=requests.Request("GET",SEARCH,params=params)
        url=req.prepare().url
        if not self.permitted(url):
            return None,url,"ROBOTS_DISALLOWED_OR_UNKNOWN",""
        elapsed=time.monotonic()-self.last
        if elapsed<self.delay:time.sleep(self.delay-elapsed)
        try:
            res=self.s.get(SEARCH,params=params,timeout=self.timeout,allow_redirects=True)
            self.last=time.monotonic()
            if res.status_code in (401,403,429):
                return None,url,"ACCESS_RESTRICTED",str(res.status_code)
            if res.status_code!=200:
                return None,url,"HTTP_ERROR",str(res.status_code)
            return res.text,url,"OK",""
        except requests.RequestException as ex:
            self.last=time.monotonic()
            return None,url,"NETWORK_ERROR",str(ex)[:200]

def articles_from_html(html,index_url,alias,code,start,cutoff):
    soup=BeautifulSoup(html,"html.parser")
    results=[]
    all_dates=[]
    for a in soup.find_all("a",href=True):
        href=urljoin(index_url,a["href"])
        parsed=urlparse(href)
        if not ARTICLE_RE.search(parsed.path):continue
        title=a.get_text(" ",strip=True)
        if not title:continue
        tr=a.find_parent("tr")
        parent=tr or a.find_parent("li") or a.parent
        nearby=parent.get_text(" ",strip=True) if parent is not None else ""
        # Do NOT parse dates from an entire page or footer.
        m=DATE_RE.search(nearby[:500])
        if not m:continue
        try:date=dt.date(int(m.group(1)),int(m.group(2)),int(m.group(3)))
        except ValueError:continue
        all_dates.append(date)
        if not start<=date<=cutoff:continue
        simple=alias.replace("*","").strip()
        if simple not in title and code not in title:continue
        results.append({
            "ticker":code,"alias":alias,"prediction_cutoff":cutoff.isoformat(),
            "lookback_start":start.isoformat(),"published_date":date.isoformat(),
            "article_title":title,"article_url":href,"index_url":index_url,
            "source":"MoneyDJ search index","quality_status":"SOURCE_URL_AND_DATE_UNVERIFIED"
        })
    return results, all_dates

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--manifest",type=Path,required=True)
    p.add_argument("--out",type=Path,default=Path("news_crawler/control_moneydj"))
    p.add_argument("--codes",default="",help="comma-separated company IDs for a pilot")
    p.add_argument("--limit-companies",type=int,default=0)
    p.add_argument("--max-pages",type=int,default=2)
    p.add_argument("--names",type=Path,help="CSV: ticker,name; historical legal-name search is often narrower")
    p.add_argument("--delay",type=float,default=3.0)
    args=p.parse_args()
    with args.manifest.open(encoding="utf-8-sig",newline="") as f: rows=list(csv.DictReader(f))
    allowed={v.strip() for v in args.codes.split(",") if v.strip()}
    if allowed: rows=[r for r in rows if r["ticker"] in allowed]
    if args.limit_companies: rows=rows[:args.limit_companies]
    names={}
    if args.names:
        with args.names.open(encoding="utf-8-sig",newline="") as f:
            names={r["ticker"]:r.get("name","").strip() for r in csv.DictReader(f)}
    client=SearchClient(delay=args.delay)
    candidates=[];audits=[];seen=set()
    for i,row in enumerate(rows,1):
        code,alias=row["ticker"],row["alias"]
        cutoff=d(row["prediction_cutoff"]);start=cutoff-dt.timedelta(days=730)
        hits=[];days=[];attempts=0;status="NO_MATCH_IN_SEARCH_PAGES";error=""
        for page in range(1,args.max_pages+1):
            body,url,rc,err=client.get(names.get(code) or alias,page)
            attempts+=1
            if rc!="OK":
                status,error=rc,err
                break
            page_hits,page_days=articles_from_html(body,url,alias,code,start,cutoff)
            days.extend(page_days)
            hits.extend(page_hits)
            if not page_days:
                status="NO_DATED_LINKS_OR_TEMPLATE_CHANGED";break
            if max(page_days)<start:
                break
        for h in hits:
            key=(code,h["published_date"],h["article_url"])
            if key not in seen:seen.add(key);candidates.append(h)
        if hits:status="CANDIDATE_URLS_UNVERIFIED"
        audits.append({"ticker":code,"alias":alias,"start":start.isoformat(),"cutoff":cutoff.isoformat(),
            "pages_attempted":attempts,"index_hits":len(days),"eligible_hits":len(hits),
            "status":status,"last_error":error})
        save(args.out/"moneydj_candidates.csv",OUTPUT,candidates)
        save(args.out/"moneydj_search_audit.csv",AUDIT,audits)
        print(f"{i}/{len(rows)} {code} {alias} {status} hits={len(hits)}",flush=True)
        if status in ("ROBOTS_DISALLOWED_OR_UNKNOWN","ACCESS_RESTRICTED"):break
    crawl=[]
    for x in candidates:
        date=d(x["published_date"])
        crawl.append({"公司":x["alias"],"公司代碼":x["ticker"],"發布日期":date.strftime("%Y/%m/%d"),
            "事件季度":qdate(date),"標題":x["article_title"],
            "文件摘要":"","原始新聞網址（可爬蟲）":x["article_url"]})
    save(args.out/"publisher_article_crawl_manifest.csv",CRAWL_HEADERS,crawl)
    print(f"Companies queried={len(audits)}, candidate direct article URLs={len(candidates)}")
if __name__=="__main__":main()
