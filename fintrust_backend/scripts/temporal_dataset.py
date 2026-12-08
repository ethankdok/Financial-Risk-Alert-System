"""Execute bounded, resumable full-industry collection and export candidate panel."""
from __future__ import annotations
import argparse
import csv
import json
import time
from collections import Counter, defaultdict
from pathlib import Path

from app.services import temporal_research_pipeline as p
from scripts.temporal_backfill import quarter_cutoff


def load_candidates(path):
    raw=json.loads(Path(path).read_text(encoding="utf-8"))
    return validate_candidates(raw.get("samples",[]) if isinstance(raw,dict) else raw)


def validate_candidates(rows):
    seen=set()
    for row in rows:
        p.ticker_check(row["ticker"])
        q=row["target_quarter"]
        quarter_cutoff(q)
        key=(row["ticker"],q)
        if key in seen or row.get("y") not in (None,0,1):
            raise ValueError("duplicate or invalid candidate")
        seen.add(key)
        if row.get("y")==1 and p.CASES.get(row["ticker"],(None,None))[0]!=q:
            raise ValueError("positive not in fixed first-event case list")
        if row["ticker"] in p.CASES and row.get("y")!=1:
            raise ValueError("known cases cannot be controls")
    return rows


def collect(store, samples, months, max_requests, sleep_seconds, retry_partial=False):
    # Coalesce overlapping case-cohort windows before sending requests.
    needed=defaultdict(set)
    for s in samples:
        for m in p.month_starts(quarter_cutoff(s["target_quarter"]),months):
            needed[(s["ticker"],int(m[:4]))].add(m)
    attempts=0
    consecutive_failures=0
    cov_cache={}
    for ticker,year in sorted(needed):
        if ticker not in cov_cache:
            cov_cache[ticker]=store.read("coverage",ticker)
        latest={}
        for c in sorted(cov_cache[ticker],key=lambda c:c["checked_at"]):
            if c["source"]=="mops":
                latest[c["window"]]=c
        pending=[m for m in sorted(needed[ticker,year]) if
                 latest.get(m,{}).get("status") not in {"listing_parsed","source_reported_empty"}]
        if not pending:
            continue
        if attempts>=max_requests or consecutive_failures>=3:
            break
        tried_year=any(c["window"].startswith(str(year)) and "Year listing" in c.get("detail","")
                       for c in cov_cache[ticker])
        if not tried_year:
            result=p.backfill_year(store,ticker,year)
            attempts+=1
            cov_cache[ticker].extend(result)
            consecutive_failures=consecutive_failures+1 if all(r["status"]=="failed" for r in result) else 0
            print(ticker,year,Counter(r["status"] for r in result),flush=True)
            time.sleep(sleep_seconds*(2**min(consecutive_failures,3)))
        elif retry_partial:
            for month in pending:
                if attempts>=max_requests or consecutive_failures>=3:
                    break
                row=p.backfill_month(store,ticker,month)
                attempts+=1
                cov_cache[ticker].append(row)
                consecutive_failures=consecutive_failures+1 if row["status"]=="failed" else 0
                print(ticker,month,row["status"],row["count"],flush=True)
                time.sleep(sleep_seconds*(2**min(consecutive_failures,3)))
    return {"requests":attempts,"planned_company_years":len(needed),
            "planned_company_months":sum(len(x) for x in needed.values()),
            "stopped_after_failures":consecutive_failures>=3}


def export(store,samples,months,output):
    output=Path(output);output.mkdir(parents=True,exist_ok=True)
    quality=Counter()
    financial=Counter()
    rows=0
    fields=set()
    records=[]
    for s in samples:
        cut=quarter_cutoff(s["target_quarter"]).isoformat()
        result=p.build_features(store,s["ticker"],cut,months)
        records.append({"sample":s,"features":result})
        for step in result["timeline"]:
            quality[step["mops_coverage"]]+=1
            financial[step["financial_indicators"]["status"]]+=1
            rows+=1
    def atomic_jsonl(path, data):
        temp=path.with_suffix(".tmp")
        with temp.open("w",encoding="utf-8") as f:
            for x in data:
                f.write(json.dumps(x,ensure_ascii=False,allow_nan=False)+"\n")
        temp.replace(path)
    atomic_jsonl(output/"candidate_sequences.jsonl",records)
    # One CSV row per observed company-month per target-quarter cohort, not
    # independent labels. Keep numeric features unscaled and missing values blank.
    def flat():
        for entry in records:
            s=entry["sample"]
            for step in entry["features"]["timeline"]:
                row={"ticker":s["ticker"],"target_quarter":s["target_quarter"],"month":step["month"],
                     "y":s.get("y"),"label_status":s.get("label_status"),"industry":s.get("industry"),
                     "coverage_mops":step["mops_coverage"],"financial_status":step["financial_indicators"]["status"],
                     "training_ready":False}
                row.update({k:step[k] for k in ("event_count_observed","official_count_observed","news_count_observed")})
                row.update({f"topic_{k}":v for k,v in step["topic_counts_observed"].items()})
                for key,val in step["text_features"].items():
                    if isinstance(val,dict):
                        row.update({f"text_{key}_{k}":v for k,v in val.items() if not isinstance(v,(dict,list))})
                    else:
                        row[f"text_{key}"]=val
                row.update({f"financial_{k}":v for k,v in step["financial_indicators"].get("features",{}).items()})
                for f in step["financial_facts"]:
                    key=f"raw_{f['metric']}_{f['unit']}"
                    row[key]=f["value"]
                    row[key+"_period"]=f["period"]
                    row[key+"_filed_at"]=f["filed_at"]
                yield row
    for row in flat():
        fields.update(row)
    temp=output/"candidate_monthly.tmp"
    with temp.open("w",encoding="utf-8-sig",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=sorted(fields));writer.writeheader()
        writer.writerows(flat())
    temp.replace(output/"candidate_monthly.csv")
    report={"candidate_samples":len(samples),"unique_companies":len({s["ticker"] for s in samples}),
            "monthly_rows":rows,"label_counts":dict(Counter(str(s.get("y")) for s in samples)),
            "mops_coverage":dict(quality),"financial_coverage":dict(financial),"training_ready":False,
            "reasons":["coverage not reconciled","historical news rights and entity identity not fully verified",
                       "labels and first-filing evidence require review"]}
    (output/"quality_report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    return report


def main():
    a=argparse.ArgumentParser()
    a.add_argument("manifest")
    a.add_argument("--months",type=int,default=24,choices=range(1,61))
    a.add_argument("--max-requests",type=int,default=100)
    a.add_argument("--sleep",type=float,default=2)
    a.add_argument("--retry-partial",action="store_true")
    a.add_argument("--export-only",action="store_true")
    a.add_argument("--output",default="data/temporal_panel")
    args=a.parse_args()
    if args.sleep<1 or args.max_requests<1:
        a.error("bounded requests and >=1 second delay required")
    store=p.Store()
    samples=load_candidates(args.manifest)
    if not args.export_only:
        print(collect(store,samples,args.months,args.max_requests,args.sleep,args.retry_partial))
    print(json.dumps(export(store,samples,args.months,args.output),ensure_ascii=False))


if __name__=="__main__":
    main()
