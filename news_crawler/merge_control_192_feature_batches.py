#!/usr/bin/env python3
# coding: utf-8
"""Merge audited historical real-news articles into 192 control 8X pre-cutoff matrix.

Each batch is a CSV already produced from actually extracted fulltext.
No article fulltext is needed at merge stage.
"""
from __future__ import annotations

import argparse,csv,datetime as dt,json,statistics
from collections import defaultdict,Counter
from pathlib import Path
from urllib.parse import urlsplit,urlunsplit

FEATURES=("negative_news_ratio","sentiment_mean","sentiment_change",
    "uncertainty_tone","litigious_tone","sentiment_volatility",
    "official_negative_ratio","risk_event_count")

def read(path):
    with Path(path).open(encoding="utf-8-sig",newline="") as f:
        return list(csv.DictReader(f))
def date(s):
    for fmt in ("%Y/%m/%d","%Y-%m-%d"):
        try:return dt.datetime.strptime((s or "").strip(),fmt).date()
        except ValueError:pass
    return None
def q(d):return f"{d.year}Q{(d.month-1)//3+1}"
def prevq(v):
    y=int(v[:4]);quarter=int(v[-1])
    return f"{y-1}Q4" if quarter==1 else f"{y}Q{quarter-1}"
def save(path,header,rows):
    p=Path(path);p.parent.mkdir(parents=True,exist_ok=True)
    with p.open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,header,extrasaction="ignore");w.writeheader();w.writerows(rows)
def canon(url):
    u=urlsplit(url.strip())
    return urlunsplit((u.scheme.lower(),u.netloc.lower(),u.path.rstrip("/"),u.query,""))
def combine(cohort,batches):
    companies={r["ticker"]:r for r in cohort}
    used={};excluded=Counter();sourcecounts=Counter()
    for batch,events_file in batches:
        rows=read(events_file)
        audit_file=Path(events_file).with_name("news_quality_audit.csv")
        audits=read(audit_file) if audit_file.is_file() else []
        flags={(r.get("company_code",""),r.get("source_url","")):r.get("quality_flags","") for r in audits}
        for e in rows:
            code=e.get("company_code","").strip()
            if code not in companies:
                excluded["not_in_control_192"]+=1;continue
            when=date(e.get("source_date",""))
            cutoff=date(companies[code].get("prediction_cutoff",""))
            if not when or not cutoff or not cutoff-dt.timedelta(days=730)<=when<=cutoff:
                excluded["outside_730_day_pre_cutoff_window"]+=1;continue
            if e.get("source_quarter","")!=q(when):
                excluded["quarter_mismatch"]+=1;continue
            if e.get("used","")!="1" or e.get("status")!="TEXT_EXTRACTED_UNVERIFIED":
                excluded["not_eligible_extracted_fulltext"]+=1;continue
            url=e.get("url","")
            if not url.startswith(("https://","http://")):
                excluded["invalid_url"]+=1;continue
            suspicious=set(flags.get((code,url),"").split("|"))
            severe={"generic_index_path","generic_page_title","publication_date_mismatch",
                    "site_search_navigation_present","text_file_missing"}
            if batch!="seed8":severe.add("company_absent")
            if suspicious & severe:
                excluded["unreliable_page_content_or_identity"]+=1;continue
            key=(code,canon(url))
            entry={**e,"batch":batch,"quality_flags":"|".join(t for t in suspicious if t),
                   "_date":when}
            if key in used:
                excluded["duplicate_company_url"]+=1
                # Prioritize audited, longer text where duplicated records disagree.
                old=used[key]
                oldscore=(len(old["quality_flags"].split("|")) if old["quality_flags"] else 0,
                          -int(old.get("text_chars") or 0))
                newscore=(len(entry["quality_flags"].split("|")) if entry["quality_flags"] else 0,
                          -int(entry.get("text_chars") or 0))
                if newscore<oldscore:used[key]=entry
                continue
            used[key]=entry
            sourcecounts[batch]+=1
    groups=defaultdict(list)
    for e in used.values():groups[e["company_code"]].append(e)
    output=[];audit_rows=[]
    for c in cohort:
        code=c["ticker"];alias=c["alias"];cutoff=date(c["prediction_cutoff"])
        ev=groups.get(code,[])
        scores=[float(x["sentiment_score"]) for x in ev]
        official=[x for x in ev if x["official_status"]=="confirmed_official_domain"]
        qscore=defaultdict(list)
        for x in ev:qscore[x["source_quarter"]].append(float(x["sentiment_score"]))
        last=q(cutoff);previous=prevq(last)
        change=statistics.mean(qscore[last])-statistics.mean(qscore[previous]) if qscore.get(last) and qscore.get(previous) else None
        chars=sum(int(x["text_chars"]) for x in ev)
        risks={(x["source_date"],t) for x in ev for t in x["risk_types"].split("|") if t}
        xvals=[
            sum(int(x["negative"]) for x in ev)/len(ev) if ev else None,
            statistics.mean(scores) if ev else None,
            change,
            100*sum(int(x["uncertainty_hits"]) for x in ev)/chars if chars else None,
            100*sum(int(x["legal_hits"]) for x in ev)/chars if chars else None,
            statistics.stdev(scores) if len(scores)>=2 else None,
            sum(int(x["negative"]) for x in official)/len(official) if official else None,
            len(risks) if ev else None
        ]
        for e in ev:
            audit_rows.append({"company_code":code,"alias":alias,"date":e["source_date"],
                 "quarter":e["source_quarter"],"title":e["source_title"],"url":e["url"],
                 "score":e["sentiment_score"],"batch":e["batch"],
                 "quality_flags":e["quality_flags"],"text_chars":e["text_chars"]})
        output.append({"company_code":code,"company":alias,
            "prediction_cutoff":cutoff.isoformat(),"label_status":c.get("label_status","provisional_zero"),
            "eligible_articles":len(ev),"article_quarters":len(qscore),
            "first_article_date":min((x["_date"] for x in ev),default=None),
            "last_article_date":max((x["_date"] for x in ev),default=None),
            "source_types":"|".join(sorted({x["batch"] for x in ev})),
            **{k:(round(v,6) if isinstance(v,float) else v) for k,v in zip(FEATURES,xvals)},
            "coverage_status":"FULLTEXT_UNVERIFIED" if ev else "NO_ELIGIBLE_NEWS"})
    return output,audit_rows,dict(excluded),dict(sourcecounts)

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--cohort",type=Path,required=True)
    p.add_argument("--batch",action="append",required=True,
                   help="batchname=/path/to/news_event_features.csv; repeat")
    p.add_argument("--out",type=Path,required=True)
    a=p.parse_args()
    cohort=read(a.cohort)
    if len(cohort)!=192 or len({r["ticker"] for r in cohort})!=192:
        raise ValueError("Expected exactly 192 distinct control firms")
    batches=[]
    for item in a.batch:
        name,sep,file=item.partition("=")
        if not sep or not Path(file).is_file():raise ValueError("Missing batch file: "+item)
        batches.append((name,Path(file)))
    rows,events,excl,sources=combine(cohort,batches)
    fields=["company_code","company","prediction_cutoff","label_status",
         "eligible_articles","article_quarters","first_article_date","last_article_date",
         "source_types",*FEATURES,"coverage_status"]
    eventcols=["company_code","alias","date","quarter","title","url",
               "score","batch","quality_flags","text_chars"]
    save(a.out/"control192_pre_cutoff_news_8X.csv",fields,rows)
    save(a.out/"control192_news_article_evidence.csv",eventcols,events)
    save(a.out/"control192_still_missing.csv",fields,[x for x in rows if not x["eligible_articles"]])
    missing={name:sum(row[name] is None for row in rows) for name in FEATURES}
    summary={"control_companies":len(rows),
      "with_retrieved_articles":sum(r["eligible_articles"]>0 for r in rows),
      "distinct_eligible_articles":len(events),
      "without_eligible_articles":sum(r["eligible_articles"]==0 for r in rows),
      "missing_by_feature":missing,
      "excluded_reasons":excl,"batch_contributions_before_dedup":sources,
      "critical_warning":"All Y=0 provisional; articles are extraction-verified but not manually fact-checked; sentiment is keyword proxy; no performance claims"}
    a.out.mkdir(parents=True,exist_ok=True)
    (a.out/"summary.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps(summary,ensure_ascii=False,indent=2),flush=True)

if __name__=="__main__":main()
