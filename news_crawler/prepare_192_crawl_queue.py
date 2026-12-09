#!/usr/bin/env python3
# coding: utf-8
"""Select reproducible historic control articles from a 192-company index audit.

This module only makes a crawl queue; sources remain UNVERIFIED until
publisher text and identity/date have been checked separately.
"""
from __future__ import annotations
import argparse,csv,datetime as dt,json
from collections import Counter,defaultdict
from pathlib import Path

CRAWL_HEADERS=("公司","公司代碼","發布日期","事件季度","標題","文件摘要","原始新聞網址（可爬蟲）")
COVERAGE=("ticker","alias","prediction_cutoff","lookback_start","search_status","indexed_candidates","selected_for_crawl","candidate_quarters","notes")

def parse_date(v):
    for fmt in ("%Y/%m/%d","%Y-%m-%d"):
        try:return dt.datetime.strptime((v or "").strip(),fmt).date()
        except ValueError:pass
    return None

def load(path):
    with Path(path).open(encoding="utf-8-sig",newline="") as f:
        return list(csv.DictReader(f))

def output(path,header,rows):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    with path.open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,header,extrasaction="ignore");w.writeheader();w.writerows(rows)

def select(cohort, candidates, audit, max_each=6):
    lookup={r["ticker"]:r for r in cohort}
    all_candidates=defaultdict(list)
    for r in candidates:
        code=r.get("ticker","").strip()
        if code not in lookup:
            continue
        when=parse_date(r.get("published_date",""))
        end=parse_date(lookup[code].get("prediction_cutoff",""))
        if not when or not end or not end-dt.timedelta(days=730)<=when<=end:
            continue
        if not r.get("article_url","").startswith("https://"):
            continue
        all_candidates[code].append((when,r))
    audit_map={r.get("ticker",""):r for r in audit}
    queue=[];coverage=[]
    for row in cohort:
        code=row["ticker"];alias=row["alias"];end=parse_date(row["prediction_cutoff"])
        if not end:raise ValueError("Invalid control cutoff "+code)
        unique={}
        for d,r in all_candidates.get(code,[]):
            unique[r["article_url"]]=(d,r)
        valid=list(unique.values())
        valid.sort(key=lambda t:(t[0],t[1].get("article_url","")),reverse=True)
        # Round-robin calendar quarters makes one firm with dense recent news
        # less likely to use all its quota in a single quarter.
        quarters=defaultdict(list)
        for d,r in valid:quarters[(d.year,(d.month-1)//3+1)].append((d,r))
        taken=[];keys=sorted(quarters,reverse=True)
        while keys and len(taken)<max_each:
            next_keys=[]
            for key in keys:
                if quarters[key]:
                    taken.append(quarters[key].pop(0))
                    if len(taken)>=max_each: break
                if quarters[key]:next_keys.append(key)
            keys=next_keys
        for d,r in taken:
            queue.append({"公司":alias,"公司代碼":code,
                "發布日期":d.strftime("%Y/%m/%d"),
                "事件季度":f"{d.year}Q{(d.month-1)//3+1}",
                "標題":r.get("article_title",""),"文件摘要":"",
                "原始新聞網址（可爬蟲）":r["article_url"]})
        search=audit_map.get(code,{})
        coverage.append({"ticker":code,"alias":alias,"prediction_cutoff":end.isoformat(),
            "lookback_start":(end-dt.timedelta(days=730)).isoformat(),
            "search_status":search.get("status","NOT_SEARCHED"),
            "indexed_candidates":len(valid),"selected_for_crawl":len(taken),
            "candidate_quarters":len(quarters),
            "notes":"candidate only; do not infer zero-news or Y=0 verification" if not valid else "indexed source URLs; manual validation still required"})
    return queue,coverage

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--cohort",required=True,type=Path)
    p.add_argument("--candidates",required=True,type=Path)
    p.add_argument("--audit",required=True,type=Path)
    p.add_argument("--out",required=True,type=Path)
    p.add_argument("--max-each",type=int,default=6)
    p.add_argument("--limit-companies",type=int,default=0)
    args=p.parse_args()
    cohort=load(args.cohort)
    if args.limit_companies:cohort=cohort[:args.limit_companies]
    queue,cov=select(cohort,load(args.candidates),load(args.audit),max_each=args.max_each)
    output(args.out/"control_crawl_manifest.csv",CRAWL_HEADERS,queue)
    output(args.out/"control_coverage_192.csv",COVERAGE,cov)
    summary={"cohort_size":len(cov),"companies_with_historical_candidates":sum(int(x["indexed_candidates"])>0 for x in cov),
       "articles_enqueued":len(queue),
       "statuses":dict(Counter(x["search_status"] for x in cov)),
       "method":"candidate indexed article URLs; maximum 6 per company spread across quarters",
       "warning":"no article is automatically verified for use as ground-truth X or Y"}
    (args.out/"coverage_summary.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps(summary,ensure_ascii=False,indent=2))

if __name__=="__main__":
    main()
