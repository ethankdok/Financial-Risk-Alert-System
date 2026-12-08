"""Resumable MOPS backfill and as-of export for a reviewed case/control manifest.

Run from fintrust_backend: python -m scripts.temporal_backfill manifest.json
No labels are inferred from an absence of announcements.
"""
from __future__ import annotations
import argparse
import json
import time
from datetime import datetime, timedelta
from pathlib import Path

from app.services import temporal_research_pipeline as p


def quarter_cutoff(period):
    import re
    if not re.fullmatch(r"\d{4}Q[1-4]",period):
        raise ValueError("invalid target quarter")
    y,q=int(period[:4]),int(period[-1])
    return datetime(y,3*q-2,1,tzinfo=p.TZ)-timedelta(microseconds=1)


def read_manifest(path):
    rows=json.loads(Path(path).read_text(encoding="utf-8"))
    seen=set()
    for row in rows:
        p.ticker_check(row["ticker"])
        quarter_cutoff(row["target_quarter"])
        key=(row["ticker"],row["target_quarter"])
        if key in seen:
            raise ValueError(f"duplicate sample {key}")
        seen.add(key)
        if row.get("y") not in (0,1) or not row.get("label_evidence"):
            raise ValueError("explicit reviewed label and evidence required")
        if not row.get("industry") or not row.get("industry_as_of"):
            raise ValueError("historical industry classification required")
        if row["y"]==0 and not row.get("control_reviewed"):
            raise ValueError("negative candidates need reviewed control status")
    return rows


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("manifest")
    parser.add_argument("--months",type=int,default=24,choices=range(1,61))
    parser.add_argument("--sleep",type=float,default=2)
    parser.add_argument("--max-requests",type=int,default=100)
    parser.add_argument("--retry-partial",action="store_true")
    parser.add_argument("--output",default="data/temporal_dataset.jsonl")
    parser.add_argument("--export-only",action="store_true")
    args=parser.parse_args()
    if args.sleep<1 or args.max_requests<1:
        parser.error("sleep must be >=1s and max-requests >=1")
    samples=read_manifest(args.manifest)
    store=p.Store()
    windows=sorted({(s["ticker"],m) for s in samples
                    for m in p.month_starts(quarter_cutoff(s["target_quarter"]),args.months)})
    requests=0
    if not args.export_only:
        for ticker,month in windows:
            history=[r for r in store.read("coverage",ticker) if r["source"]=="mops" and r["window"]==month]
            latest=max(history,key=lambda r:r["checked_at"]) if history else None
            if latest and latest["status"] in ("listing_parsed","source_reported_empty"):
                continue
            if latest and latest["status"]=="partial" and not args.retry_partial:
                continue
            if requests>=args.max_requests:
                break
            result=p.backfill_month(store,ticker,month)
            requests+=1
            print(ticker,month,result["status"],result["count"],flush=True)
            time.sleep(args.sleep)
    output=Path(args.output)
    output.parent.mkdir(parents=True,exist_ok=True)
    temp=output.with_suffix(output.suffix+".tmp")
    with temp.open("w",encoding="utf-8") as f:
        for s in samples:
            features=p.build_features(store,s["ticker"],quarter_cutoff(s["target_quarter"]).isoformat(),args.months)
            f.write(json.dumps({"sample":s,"features":features},ensure_ascii=False,allow_nan=False)+"\n")
    temp.replace(output)
    print(f"requests={requests}, samples={len(samples)}, output={output}; not training-ready until coverage and labels are accepted")


if __name__=="__main__":
    main()
