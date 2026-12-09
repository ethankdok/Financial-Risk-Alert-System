#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Test public MoneyDJ archive date-filter GET params exposed by its date form."""
import json,time,re,requests
from bs4 import BeautifulSoup
from urllib.robotparser import RobotFileParser
s=requests.Session()
UA="FinTrustAcademicResearch/1.0 (public-research-index-only)"
s.headers.update({"User-Agent":UA})
site="https://www.moneydj.com"
endpoint=site+"/KMDJ/search/list.aspx"
robots=s.get(site+"/robots.txt",timeout=12)
rp=RobotFileParser()
if robots.status_code==200:
    rp.parse(robots.text.splitlines())
else:
    if robots.status_code!=404:raise SystemExit("No confirmed robots policy")
for code,name,start,end in [
    ("1802","台玻","2018/07/01","2020/06/30"),
    ("1809","中釉","2018/07/01","2020/06/30"),
    ("1817","凱撒衛","2018/07/01","2020/06/30")]:
    params={"_Query_":name,"_QueryType_":"NW","last":start,"end":end,"count":"100"}
    req=requests.Request("GET",endpoint,params=params).prepare().url
    if robots.status_code==200 and not rp.can_fetch(UA,req):raise SystemExit("Date filter is disallowed by robots")
    res=s.get(endpoint,params=params,timeout=22)
    soup=BeautifulSoup(res.text,"html.parser")
    dates=re.findall(r"20\d\d[-/]\d\d[-/]\d\d",soup.get_text(" ",strip=True))
    pages=[]
    for a in soup.find_all("a",href=True):
        if "/news/newsviewer.aspx" in a["href"].lower():
            title=a.get_text(" ",strip=True)
            if title:pages.append((title[:90],a.parent.parent.get_text(" ",strip=True)[-90:]))
    print(json.dumps({"ticker":code,"url":res.url,"status":res.status_code,
        "article_links_count":len(pages),"dates":dates[:10],"examples":pages[:5]},ensure_ascii=False),flush=True)
    time.sleep(3)
