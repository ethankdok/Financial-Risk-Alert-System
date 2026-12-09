#!/usr/bin/env python3
# coding: utf-8
"""Probe publicly documented FinMind historical TaiwanStockNews availability."""
import json
import os
import time
import requests
from pathlib import Path

ENDPOINT="https://api.finmindtrade.com/api/v4/data"
CASES=[
    ("known_2330_2020-04-01",{"dataset":"TaiwanStockNews","data_id":"2330","start_date":"2020-04-01"}),
    ("control_1802_2020-04-01",{"dataset":"TaiwanStockNews","data_id":"1802","start_date":"2020-04-01"}),
    ("all_companies_2020-04-01",{"dataset":"TaiwanStockNews","start_date":"2020-04-01"}),
]
s=requests.Session()
token=os.getenv("FINMIND_TOKEN","").strip()
headers={"Accept":"application/json","User-Agent":"FinTrustAcademicResearch/1.0"}
if token: headers["Authorization"]="Bearer "+token
out=[]
for label,params in CASES:
    try:
        r=s.get(ENDPOINT,params=params,headers=headers,timeout=25)
        result={"case":label,"http_status":r.status_code}
        try:
            obj=r.json()
            rows=obj.get("data",[]) if isinstance(obj,dict) else []
            result.update(status=obj.get("status"),msg=str(obj.get("msg",""))[:200],rows=len(rows) if isinstance(rows,list) else None,
                          sample_keys=list(rows[0]) if isinstance(rows,list) and rows else [],
                          sample_dates=[str(x.get("date","")) for x in rows[:3]] if isinstance(rows,list) else [])
        except ValueError:result["body_preview"]=r.text[:100]
        out.append(result)
        print(json.dumps(result,ensure_ascii=False),flush=True)
        if r.status_code in (401,403,429):
            print("Stop after authorization/rate limit status")
            break
    except requests.RequestException as e:
        out.append({"case":label,"status":"REQUEST_ERROR","error":str(e)[:160]})
    time.sleep(3)
p=Path("news_crawler/finmind_probe.json")
p.write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding="utf-8")
