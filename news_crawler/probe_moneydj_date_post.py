#!/usr/bin/env python3
# coding: utf-8
"""Test legitimate MoneyDJ archival date search via its published ASP.NET form."""
from __future__ import annotations
import requests, bs4, json, re, time
from urllib.parse import urlencode
from urllib.robotparser import RobotFileParser
ROOT="https://www.moneydj.com"
ENDPOINT=ROOT+"/KMDJ/search/list.aspx"
UA="FinTrustAcademicResearch/1.0 (public-research-index-only)"
session=requests.Session();session.headers.update({"User-Agent":UA})
robots=session.get(ROOT+"/robots.txt",timeout=15)
if robots.status_code==200:
    rp=RobotFileParser();rp.parse(robots.text.splitlines())
    if not rp.can_fetch(UA,ENDPOINT):raise SystemExit("robots disallows index")
elif robots.status_code!=404:raise SystemExit("robots unavailable")
for code,alias,start,end in [
  ("1802","台玻","2018/07/01","2020/06/30"),
  ("1809","中釉","2018/07/01","2020/06/30")
]:
    params={"_QueryType_":"NW","_Query_":alias,"index1":1}
    initial=session.get(ENDPOINT,params=params,timeout=15)
    if initial.status_code!=200:print("GET_ERROR",initial.status_code);break
    soup=bs4.BeautifulSoup(initial.text,"html.parser")
    form=soup.find("form")
    data={}
    for inp in form.find_all("input",attrs={"name":True}):
        name=inp.get("name")
        if inp.get("type","").lower() not in ("image","submit","button","reset"):
            data[name]=inp.get("value") or ""
    data.update({
      "ctl00$ctl00$MainContent$Functions$dp$txtStart":start,
      "ctl00$ctl00$MainContent$Functions$dp$txtEnd":end,
      "ctl00$ctl00$MainContent$Functions$dp$SearchCount":"100",
      "ctl00$ctl00$MainContent$Functions$dp$btnDateSearch.x":"10",
      "ctl00$ctl00$MainContent$Functions$dp$btnDateSearch.y":"10",
    })
    time.sleep(3)
    res=session.post(initial.url,data=data,timeout=25,allow_redirects=True)
    html=bs4.BeautifulSoup(res.text,"html.parser")
    dates=re.findall(r"20\d\d[-/]\d\d[-/]\d\d",html.get_text(" ",strip=True))
    rows=[]
    for a in html.find_all("a",href=True):
        if "newsviewer.aspx" in a["href"].lower() and a.get_text(" ",strip=True):
            rows.append({"title":a.get_text(" ",strip=True)[:70],"context":a.parent.parent.get_text(" ",strip=True)[-160:]})
    print(json.dumps({"ticker":code,"status":res.status_code,"url":res.url,"form_dates":[start,end],
      "dates_seen":dates[:12],"page_article_count":len(rows),"examples":rows[:4],
      "returned_form_values":[(x.get("name"),x.get("value")) for x in html.select("input[name*=txtStart],input[name*=txtEnd]")][:3]},
       ensure_ascii=False),flush=True)
    time.sleep(4)
