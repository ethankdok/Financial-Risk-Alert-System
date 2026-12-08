"""Construct full-industry candidate cohorts from dated market snapshots.

Do not mistake the current listed company directory for historical membership.
"""
from __future__ import annotations
import csv
import json
import argparse
import re
from datetime import date
from pathlib import Path
from app.services.temporal_research_pipeline import CASES, ticker_check, parse_date
from scripts.temporal_backfill import quarter_cutoff


def cohort(rows, *, provisional=False):
    """Input: ticker, name, industry_code, market, snapshot_date, source_url.
    Each snapshot must contain the complete exchange population for that date.
    Only same-date snapshots are used together, never today's survivors as history.
    """
    by_date={}
    for r in rows:
        code=ticker_check(str(r["ticker"]))
        day=parse_date(r["snapshot_date"])
        if r["market"] not in ("TWSE","TPEx"):
            raise ValueError("invalid market")
        if not r.get("industry_code") or not r.get("source_url"):
            raise ValueError("industry and provenance required")
        group=by_date.setdefault(day,{})
        if code in group:
            raise ValueError(f"duplicate ticker {code} on {day}")
        group[code]=r
    output={}
    missing=[]
    for positive,(period,last) in CASES.items():
        cut=quarter_cutoff(period).date()
        eligible=[d for d in by_date if d<=cut]
        if not eligible:
            missing.append({"ticker":positive,"target_quarter":period,"reason":"no historical universe snapshot"})
            continue
        day=max(eligible)
        members=by_date[day]
        if (cut-day).days>92 or positive not in members or {r["market"] for r in members.values()}!={"TWSE","TPEx"}:
            missing.append({"ticker":positive,"target_quarter":period,"reason":"missing case, exchange or timely snapshot"})
            continue
        if not all(str(r.get("snapshot_complete","")).lower()=="true" for r in members.values()):
            missing.append({"ticker":positive,"target_quarter":period,"reason":"snapshot completeness not established"})
            continue
        industry=members[positive]["industry_code"]
        for ticker,r in members.items():
            if r["industry_code"]!=industry:
                continue
            # Known cases are never treated as clean controls in another cohort.
            if ticker in CASES and ticker!=positive:
                if CASES[ticker][0]!=period:
                    continue
            key=(ticker,period)
            y=int(ticker in CASES and CASES[ticker][0]==period)
            if not y and not provisional:
                # Build all candidates anyway; label becomes eligible only after review.
                status="unreviewed_control"
            else:
                status="project_case" if y else "provisional_zero"
            item=output.setdefault(key,{"ticker":ticker,"name":r.get("name"),"target_quarter":period,
                "industry":industry,"industry_as_of":day.isoformat(),"market":r["market"],
                "universe_source":r["source_url"],"y":y if y or provisional else None,
                "label_status":status,"label_evidence":"project supplied case periods" if y else None,
                "control_reviewed":False,"case_cohorts":[]})
            item["case_cohorts"].append(positive)
    return {"samples":sorted(output.values(),key=lambda x:(x["target_quarter"],x["ticker"])),
            "missing_cases":missing,"historical_universe_complete":not missing}


def main():
    p=argparse.ArgumentParser()
    p.add_argument("snapshots_csv")
    p.add_argument("--output",default="data/temporal_industry_cohort.json")
    p.add_argument("--provisional-zero",action="store_true")
    a=p.parse_args()
    with open(a.snapshots_csv,encoding="utf-8-sig",newline="") as f:
        result=cohort(list(csv.DictReader(f)),provisional=a.provisional_zero)
    out=Path(a.output);out.parent.mkdir(parents=True,exist_ok=True)
    out.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
    print(f"samples={len(result['samples'])}, unresolved_cases={len(result['missing_cases'])}")


if __name__=="__main__":
    main()
