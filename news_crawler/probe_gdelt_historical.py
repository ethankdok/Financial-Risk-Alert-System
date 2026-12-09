#!/usr/bin/env python3
# coding: utf-8
"""Check public GDELT DOC API historical candidate availability, no article fulltext."""
import requests, json, time
from urllib.parse import urlencode
from urllib.robotparser import RobotFileParser
ENDPOINT="https://api.gdeltproject.org/api/v2/doc/doc"
cases=[
("台玻","20190101000000","20200630235959"),
("中釉","20190101000000","20200630235959"),
("台塑化","20210101000000","20220930235959"),
("中鼎","20190101000000","20200930235959"),
("大台北","20210101000000","20220930235959"),
]
headers={"User-Agent":"FinTrustAcademicResearch/1.0 (public-news-index-only)","Accept":"application/json"}
session=requests.Session();session.headers.update(headers)
try:
    r=session.get("https://api.gdeltproject.org/robots.txt",timeout=10)
    if r.status_code==404:allowed=True
    elif r.status_code==200:
        rp=RobotFileParser();rp.parse(r.text.splitlines());allowed=rp.can_fetch(headers["User-Agent"],ENDPOINT)
    else:allowed=False
except requests.RequestException:allowed=False
if not allowed:
    print("GDELT indexing not attempted: robots unavailable/disallowed");raise SystemExit(0)
for alias,start,end in cases:
    args={"query":f'"{alias}"',"mode":"artlist","maxrecords":30,
           "startdatetime":start,"enddatetime":end,"format":"json"}
    try:
        r=session.get(ENDPOINT,params=args,timeout=25)
        obj=r.json() if r.status_code==200 and r.text.strip().startswith("{") else {}
        articles=obj.get("articles",[])
        print(json.dumps({"company":alias,"http_status":r.status_code,"n":len(articles),
          "sample":[{"url":a.get("url","")[:160],"title":a.get("title","")[:100],
           "seendate":a.get("seendate",""),"language":a.get("language","")} for a in articles[:4]],
          "error_prefix":r.text[:180] if r.status_code!=200 else ""},ensure_ascii=False),flush=True)
        if r.status_code in (401,403,429):break
    except requests.RequestException as exc:print(json.dumps({"company":alias,"error":str(exc)[:200]}))
    time.sleep(4)
