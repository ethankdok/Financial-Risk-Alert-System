#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""FinTrust research-only headline/full-text feature extraction.

Input: crawl_results.csv + articles/*.txt emitted by crawl_news.py.
Outputs:
  news_event_features.csv : per-article heuristic signals and audit flags
  news_quarter_features.csv : per-company, per-quarter eight X features
No look-ahead Y labels are calculated here. Scores are NOT calibrated probabilities.
"""
from __future__ import annotations
import argparse
import csv
import datetime as dt
import math
import re
import statistics
from collections import defaultdict
from pathlib import Path

POSITIVE = ("成長", "年增", "獲利", "改善", "突破", "核准", "獲獎", "收足", "營收增加", "合作", "績優", "轉盈", "新高")
NEGATIVE = ("虧損", "淨損", "逾期", "裁罰", "判刑", "訴訟", "違反", "保留意見", "信用損失", "減損", "內控缺失", "重編", "不實", "損失", "倒閉", "違約")
NEGATIVE_WEAK = ("更正", "暫停", "延期", "延長", "處置", "注意交易", "放棄", "辭任", "減資", "催繳", "異動", "展延", "調查")
UNCERTAINTY = ("可能", "預計", "擬", "尚未", "未確定", "不確定", "計畫", "評估", "風險", "有待", "展望", "展延", "意向書", "非拘束", "估計")
LEGAL = ("訴訟", "裁罰", "違反", "判刑", "法院", "調查", "求償", "刑事", "民事", "判決", "內控", "證交法", "處分", "監管")
RISK_RULES = {
    "financial_revision": r"財報.{0,12}更正|更正.{0,18}(財報|財務|營收|iXBRL|關係人)|重編",
    "auditor_opinion": r"會計師.{0,12}(意見|報告)|保留意見|核閱報告|查核意見",
    "legal_regulatory": r"訴訟|裁罰|違反|判刑|判決|證交法|求償",
    "financial_stress": r"虧損|淨損|逾期|信用損失|流動性|資金缺口|違約|減損",
    "financing_change": r"暫停.{0,8}現增|催繳|私募|減資.{0,8}彌補|延期.{0,8}繳款",
    "governance": r"(董事|主管|總經理).{0,8}(辭任|異動)|內部稽核主管異動",
    "trading_attention": r"處置股|注意交易|注意股票",
}
SOURCE_OFFICIAL_DOMAINS = ("mops.twse.com.tw", "twse.com.tw", "tpex.org.tw")
FEATURES = ("negative_news_ratio", "sentiment_mean", "sentiment_change",
            "uncertainty_tone", "litigious_tone", "sentiment_volatility",
            "official_negative_ratio", "risk_event_count")
EVENT_COLUMNS = ("company_code","source_date","source_quarter","source_title","url","status",
                 "used","exclusion_reason","text_chars","sentiment_score","negative",
                 "uncertainty_hits","legal_hits","official_status","risk_types")
QUARTER_COLUMNS = ("company_code","quarter","news_count","eligible_count","excluded_count",
                   "official_confirmed_count",*FEATURES,"quality_status")

def hits(text, words):
    return sum(text.count(word) for word in words)

def quarter_of(date):
    return f"{date.year}Q{(date.month - 1)//3 + 1}"

def next_quarter(q):
    year,part = q.split("Q")
    y, v = int(year), int(part)
    return f"{y+1}Q1" if v == 4 else f"{y}Q{v+1}"

def between_quarters(start, end):
    current = start
    while True:
        yield current
        if current == end:
            break
        current = next_quarter(current)

def parse_date(s):
    s=(s or "").strip()
    for fmt in ("%Y/%m/%d","%Y-%m-%d"):
        try:
            return dt.datetime.strptime(s[:10], fmt).date()
        except ValueError:
            pass
    return None

def analyze_text(text):
    """Rule-based dictionary proxy, NOT a validated Chinese finance classifier."""
    normalized = re.sub(r"\s+", "", text or "")
    pos, neg, weak = hits(normalized, POSITIVE), hits(normalized, NEGATIVE), hits(normalized, NEGATIVE_WEAK)
    score = max(-1.0, min(1.0, (2*pos-2*neg-weak) / 3.0))
    risk_types = [name for name,pattern in RISK_RULES.items() if re.search(pattern, normalized)]
    return {"score": score, "negative": int(score <= -1/3),
            "uncertainty":hits(normalized,UNCERTAINTY),
            "legal":hits(normalized,LEGAL), "chars":len(normalized),
            "risks":risk_types}

def score_rows(crawl_path, text_root, review_path=None, cutoff=None):
    """Only successfully extracted, review-cleared articles can enter model X."""
    reviews={}
    if review_path:
        with Path(review_path).open(encoding="utf-8-sig",newline="") as fh:
            for r in csv.DictReader(fh):
                reviews[(r.get("company_code",""),r.get("url",""))]=(r.get("approved","").strip().lower() in ("1","yes","true","y"))
    events=[]
    with Path(crawl_path).open(encoding="utf-8-sig", newline="") as fh:
        rows=list(csv.DictReader(fh))
    for row in rows:
        code=row.get("company_code","").strip()
        date=parse_date(row.get("source_date",""))
        source_q=row.get("source_quarter","").strip()
        status=row.get("status","").strip()
        output={"company_code":code,"source_date":row.get("source_date",""),
            "source_quarter":source_q,"source_title":row.get("source_title",""),
            "url":row.get("url",""),"status":status,
            "used":0,"exclusion_reason":"","text_chars":"","sentiment_score":"",
            "negative":"","uncertainty_hits":"","legal_hits":"",
            "official_status":"unknown","risk_types":""}
        reason=""
        if not code or not date or not source_q:
            reason="invalid_company_date_or_quarter"
        elif source_q != quarter_of(date):
            reason="quarter_mismatch"
        elif cutoff and date > cutoff:
            reason="after_cutoff"
        elif status != "TEXT_EXTRACTED_UNVERIFIED":
            reason="not_extracted"
        elif (row.get("date_conflict","") or row.get("published_date_conflict","")).strip():
            reason="published_date_conflict"
        elif review_path and not reviews.get((code,row.get("url","")),False):
            reason="not_manually_approved"
        else:
            rel=(row.get("text_file","") or row.get("saved_text_file","")).strip()
            root=Path(text_root).resolve()
            path=(root/rel).resolve()
            if not rel or not path.is_relative_to(root) or not path.is_file():
                reason="missing_or_unsafe_text_file"
            else:
                text=path.read_text(encoding="utf-8",errors="replace")
                if len(text.strip()) < 120:
                    reason="text_too_short"
                else:
                    a=analyze_text(text)
                    output.update(used=1,text_chars=a["chars"],
                                  sentiment_score=round(a["score"],6),
                                  negative=a["negative"],
                                  uncertainty_hits=a["uncertainty"],
                                  legal_hits=a["legal"],
                                  risk_types="|".join(a["risks"]))
                    from urllib.parse import urlparse
                    host=urlparse(row.get("final_url") or row.get("url","")).hostname or ""
                    # Never infer "official" from a reposted announcement title.
                    output["official_status"]="confirmed_official_domain" if any(
                        host == d or host.endswith("."+d) for d in SOURCE_OFFICIAL_DOMAINS
                    ) else "unverified_source"
        output["exclusion_reason"]=reason
        events.append(output)
    # Deduplicate identical URLs per company and quarter; retain first valid copy.
    seen=set()
    for e in events:
        if e["used"]:
            key=(e["company_code"],e["source_quarter"],e["url"])
            if key in seen:
                e.update(used=0,exclusion_reason="duplicate_url")
            else:
                seen.add(key)
    return events

def aggregate(events, quarter_grid=None):
    """Missing coverage remains NA, never silently 0."""
    by_q=defaultdict(list)
    for e in events:
        key=(e["company_code"],e["source_quarter"])
        if all(key): by_q[key].append(e)
    if quarter_grid:
        with Path(quarter_grid).open(encoding="utf-8-sig",newline="") as fh:
            requested={(r["company_code"].strip(),r["quarter"].strip()) for r in csv.DictReader(fh)}
    else:
        requested=set()
        codes=sorted(set(c for c,_ in by_q))
        for code in codes:
            qs=sorted(q for c,q in by_q if c==code)
            if qs:
                requested.update((code,q) for q in between_quarters(qs[0],qs[-1]))
    output=[]
    means={}
    for code,q in sorted(requested):
        es=by_q.get((code,q),[])
        valid=[e for e in es if e["used"]]
        scores=[float(e["sentiment_score"]) for e in valid]
        confirmed=[e for e in valid if e["official_status"]=="confirmed_official_domain"]
        mean=statistics.mean(scores) if scores else None
        prev_q=f"{int(q[:4])-1}Q4" if q.endswith("Q1") else f"{q[:4]}Q{int(q[-1])-1}"
        prev=means.get((code,prev_q))
        char_total=sum(int(e["text_chars"]) for e in valid)
        distinct_risks={(e["source_date"],risk) for e in valid for risk in e["risk_types"].split("|") if risk}
        x={
            "negative_news_ratio":sum(int(e["negative"]) for e in valid)/len(valid) if valid else None,
            "sentiment_mean":mean,
            "sentiment_change":mean-prev if mean is not None and prev is not None else None,
            "uncertainty_tone":100*sum(int(e["uncertainty_hits"]) for e in valid)/char_total if char_total else None,
            "litigious_tone":100*sum(int(e["legal_hits"]) for e in valid)/char_total if char_total else None,
            "sentiment_volatility":statistics.stdev(scores) if len(scores)>=2 else None,
            "official_negative_ratio":sum(int(e["negative"]) for e in confirmed)/len(confirmed) if confirmed else None,
            "risk_event_count":len(distinct_risks) if valid else None,
        }
        means[(code,q)]=mean
        output.append({"company_code":code,"quarter":q,"news_count":len(es),
             "eligible_count":len(valid),"excluded_count":len(es)-len(valid),
             "official_confirmed_count":len(confirmed),
             **{k:round(v,6) if isinstance(v,float) else v for k,v in x.items()},
             "quality_status":"UNVERIFIED_TEXT_PROXY" if valid else "NO_ELIGIBLE_FULLTEXT"})
    return output

def save_csv(path,fields,records):
    path=Path(path); path.parent.mkdir(parents=True,exist_ok=True)
    with path.open("w",encoding="utf-8-sig",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=fields,extrasaction="ignore")
        writer.writeheader(); writer.writerows(records)

def main():
    ap=argparse.ArgumentParser(description="FinTrust 新聞全文 → 8 個可重算的季度研究特徵")
    ap.add_argument("--crawl",required=True,help="爬蟲輸出 crawl_results.csv")
    ap.add_argument("--articles",required=True,help="爬蟲輸出根目錄（含 articles/）")
    ap.add_argument("--out",default="news_crawler/feature_results")
    ap.add_argument("--quarters",help="可選 company_code,quarter CSV；用來對齊原201季")
    ap.add_argument("--review",help="可選人工審核 CSV：company_code,url,approved（推薦）")
    ap.add_argument("--cutoff",help="可選 YYYY-MM-DD；排除晚於此日的新聞")
    args=ap.parse_args()
    cutoff=parse_date(args.cutoff) if args.cutoff else None
    if args.cutoff and not cutoff: ap.error("invalid --cutoff, expected YYYY-MM-DD")
    events=score_rows(args.crawl,args.articles,args.review,cutoff)
    quarters=aggregate(events,args.quarters)
    output=Path(args.out)
    save_csv(output/"news_event_features.csv",EVENT_COLUMNS,events)
    save_csv(output/"news_quarter_features.csv",QUARTER_COLUMNS,quarters)
    print(f"處理 {len(events)} 篇來源；可分析全文 {sum(int(x['used']) for x in events)} 篇；輸出 {len(quarters)} 季。")
    print(f"輸出：{output.resolve()}")
    print("警告：詞典分數僅研究代理值，須核實內容、發布時間、來源與 Y_next；不是財報舞弊機率。")

if __name__ == "__main__":
    main()
