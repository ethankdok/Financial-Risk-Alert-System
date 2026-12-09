#!/usr/bin/env python3
# coding: utf-8
"""Inspect MoneyDJ archive search form controls to locate permissible date filters."""
import json,requests,bs4,time
from urllib.parse import urlencode
from urllib.robotparser import RobotFileParser
url="https://www.moneydj.com/KMDJ/search/list.aspx"
session=requests.Session()
session.headers.update({"User-Agent":"FinTrustAcademicResearch/1.0 (public-research-index-only)"})
r=session.get("https://www.moneydj.com/robots.txt",timeout=12)
rp=RobotFileParser()
if r.status_code==200:rp.parse(r.text.splitlines())
if r.status_code!=404 and (r.status_code!=200 or not rp.can_fetch(session.headers["User-Agent"],url)):
    raise SystemExit("INDEX_ROBOTS_DISALLOWED")
for term in ["台玻","台灣玻璃工業股份有限公司","凱撒衛"]:
    params={"_QueryType_":"NW","_Query_":term,"index1":"1"}
    request_url=url+"?"+urlencode(params)
    if not rp.can_fetch(session.headers["User-Agent"],request_url):raise SystemExit("REQUEST_ROBOTS_DISALLOWED")
    response=session.get(url,params=params,timeout=20)
    soup=bs4.BeautifulSoup(response.text,"html.parser")
    inputs=[]
    for x in soup.select("form input,form select, form button"):
        if len(inputs)>=90:break
        inputs.append({"tag":x.name,"name":x.get("name"),"id":x.get("id"),"type":x.get("type"),
                       "value":str(x.get("value",""))[:80],"placeholder":x.get("placeholder",""),
                       "options":([(y.get("value"),y.get_text(" ",strip=True)) for y in x.find_all("option")[:6]] if x.name=="select" else None)})
    forms=[{"id":x.get("id"),"action":x.get("action"),"method":x.get("method")} for x in soup.find_all("form")[:15]]
    print(json.dumps({"query":term,"status":response.status_code,"effective_url":response.url,"forms":forms,"inputs":inputs,
          "date_like_names":[x["name"] for x in inputs if x.get("name") and any(k in (x["name"]+" "+(x.get("id") or "")).lower() for k in ("date","time","start","end","from","to"))]},
          ensure_ascii=False),flush=True)
    time.sleep(3)
