#!/usr/bin/env python3
# coding: utf-8
"""Check whether public official MOPS historical disclosure endpoints serve research-era filings."""
import requests,json,time,re
from urllib.robotparser import RobotFileParser
from bs4 import BeautifulSoup

hosts=["https://mopsov.twse.com.tw","https://mops.twse.com.tw"]
UA="FinTrustAcademicResearch/1.0 (public-announcements-academic-probe)"
for base in hosts:
    s=requests.Session();s.headers.update({"User-Agent":UA,"Accept-Language":"zh-TW,zh;q=0.9"})
    try:
        robots=s.get(base+"/robots.txt",timeout=10)
        if robots.status_code==200:
            rp=RobotFileParser();rp.parse(robots.text.splitlines())
            allowed=rp.can_fetch(UA,base+"/mops/web/ajax_t05st01")
        else:
            allowed=robots.status_code==404
        if not allowed:
            print(json.dumps({"host":base,"status":"ROBOTS_DISALLOWED_OR_UNKNOWN","robots_http":robots.status_code}))
            continue
    except requests.RequestException as e:
        print(json.dumps({"host":base,"status":"ROBOTS_UNKNOWN","error":str(e)[:120]}))
        continue
    for company,roc_year in [("1802","109"),("1809","109")]:
        params={"firstin":"1","TYPEK":"all","co_id":company,
                "year":roc_year,"month":"6","b_date":"","e_date":""}
        try:
            r=s.post(base+"/mops/web/ajax_t05st01",data=params,timeout=18)
            soup=BeautifulSoup(r.text,"html.parser")
            txt=soup.get_text(" ",strip=True)
            print(json.dumps({"host":base,"ticker":company,"status":r.status_code,
               "response_chars":len(txt),"table_rows":len(soup.select("tr")),
               "has_data":any(t in txt for t in ("董事","重大訊息","主旨","發言","公告")),
               "body_prefix":txt[:180]},ensure_ascii=False),flush=True)
            if r.status_code in (403,429):break
        except requests.RequestException as e:
            print(json.dumps({"host":base,"ticker":company,"error":str(e)[:120]}))
        time.sleep(3)
