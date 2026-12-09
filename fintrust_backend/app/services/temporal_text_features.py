"""Versioned candidate text features. No fitting or feature selection here."""
from __future__ import annotations

import math
import re
import statistics
import unicodedata
from collections import Counter
from datetime import datetime, timedelta, timezone
from html import unescape

TZ = timezone(timedelta(hours=8))
VERSION = "zh-finance-lexicon-provisional-v1"
OFFICIAL = {"mops","twse","tpex"}
POSITIVE = ("成長","增加","獲利","改善","回升","創新高","訂單增加","復甦","突破","上修","擴大")
NEGATIVE = ("虧損","衰退","下滑","減少","逾期","呆帳","減損","信用損失","違約","裁罰","停工","下修","資金短缺","跳票","財報不實")
UNCERTAINTY = ("可能","預計","預估","不確定","尚未","待確認","暫停","延後","風險","研議","擬","估計")
LITIGIOUS = ("訴訟","起訴","判決","法院","求償","裁罰","違法","違約","仲裁","檢調","證券交易法")
RISK_TOPICS = {"filing_correction","governance_change","credit_loss","legal","market_attention","clarification","related_party"}
FIELDS = ("negative_news_ratio","sentiment_mean","sentiment_change","uncertainty_tone",
          "litigious_tone","sentiment_volatility","official_negative_ratio","risk_event_count")


def normalized(text):
    return " ".join(unicodedata.normalize("NFKC", unescape(re.sub(r"<[^>]*>", " ", str(text or "")))).split())


def hits(text, words):
    # Longest alternatives first, non-overlapping occurrences within each dictionary.
    return len(re.findall("|".join(map(re.escape, sorted(set(words),key=lambda w:(-len(w),w)))),text))


def score(text):
    positive, negative = hits(text,POSITIVE),hits(text,NEGATIVE)
    return (positive-negative)/(positive+negative) if positive+negative else 0.0


def timestamp(row):
    dt=datetime.fromisoformat(row["published_at"].replace("Z","+00:00"))
    if dt.tzinfo is None:
        raise ValueError("naive timestamp")
    return dt.astimezone(TZ)


def headline(row):
    return normalized(row["title"])


def dedup(rows):
    # Only exact normalized title/time/source-family matches. Not fuzzy merging:
    # similar headlines can be different transactions. Preserve raw observations.
    unique={}
    for row in sorted(rows,key=lambda r:(timestamp(r),r.get("id",""))):
        key=row.get("event_key") or (row["source"] in OFFICIAL, timestamp(row).date(), headline(row))
        size=lambda r:len(r.get("text") or "")+len(r.get("body_text") or "")
        if key not in unique or size(row)>size(unique[key]):
            unique[key]=row
    return list(unique.values())


def sentiment(rows):
    scores=[score(headline(r)) for r in rows if headline(r)]
    return scores


def aggregate(rows, prior_rows=()):
    """All eight candidate features; headline-only comparability, versioned provisional dictionary.

    Missing text/zero denominator -> None. Counts represent observed records only,
    not complete population counts. No label or later news is used.
    """
    unique=dedup(rows)
    news=[r for r in unique if r["source"] not in OFFICIAL]
    official=[r for r in unique if r["source"] in OFFICIAL]
    ns,os=sentiment(news),sentiment(official)
    previous=sentiment([r for r in dedup(prior_rows) if r["source"] not in OFFICIAL])
    text=[headline(r) for r in news if headline(r)]
    chars=sum(len(re.findall(r"[\w\u4e00-\u9fff]",s)) for s in text)
    nmean=statistics.mean(ns) if ns else None
    return {
        "negative_news_ratio":sum(x<0 for x in ns)/len(ns) if ns else None,
        "sentiment_mean":nmean,
        "sentiment_change":nmean-statistics.mean(previous) if nmean is not None and previous else None,
        "uncertainty_tone":1000*sum(hits(s,UNCERTAINTY) for s in text)/chars if chars else None,
        "litigious_tone":1000*sum(hits(s,LITIGIOUS) for s in text)/chars if chars else None,
        "sentiment_volatility":statistics.pstdev(ns) if len(ns)>=2 else None,
        "official_negative_ratio":sum(x<0 for x in os)/len(os) if os else None,
        "risk_event_count":sum(len(set(r.get("topics",()))&RISK_TOPICS) for r in unique) if unique else None,
        "observed_event_count":len(unique),
        "observed_news_count":len(ns),
        "observed_official_count":len(os),
        "observed_previous_news_count":len(previous),
        "news_headline_characters":chars,
        "feature_version":VERSION,
        "text_scope":"headline_only",
    }


def quarter_start(dt):
    return datetime(dt.year,3*((dt.month-1)//3)+1,1,tzinfo=TZ)


def previous_quarter_start(dt):
    return quarter_start(quarter_start(dt)-timedelta(days=1))


def features_asof(rows, cutoff):
    local=cutoff.astimezone(TZ)
    all_past=[r for r in rows if timestamp(r)<=local]
    # The last COMPLETE quarter at cutoff, and the one before it.
    q=quarter_start(local)
    next_q=quarter_start(q+timedelta(days=100))
    if local >= next_q-timedelta(seconds=1):
        # At exact quarter end use that completed quarter.
        end=next_q
        start=q
    else:
        end=q
        start=previous_quarter_start(q)
    prev=previous_quarter_start(start)
    cur=[r for r in all_past if start<=timestamp(r)<end]
    previous=[r for r in all_past if prev<=timestamp(r)<start]
    output=aggregate(cur,previous)
    output["quarter_start"]=start.date().isoformat()
    output["quarter_end_exclusive"]=end.date().isoformat()
    for days in (30,90,180,365):
        window=[r for r in all_past if local-timedelta(days=days)<timestamp(r)<=local]
        output[f"window_{days}d"]=aggregate(window)
    return output
