"""Research ingestion: immutable observations, source coverage, point-in-time features."""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import unicodedata
from collections import Counter, defaultdict
from functools import lru_cache
import tempfile
import time
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import httpx
from lxml import etree, html

from app.services.official_event_sources import (
    MOPS_MATERIAL_LISTING_URL, _material_event_query_params, _mops_request,
    _is_blocked_by_source_text, classify_material_event,
)

TZ = timezone(timedelta(hours=8))
TWSE = "https://openapi.twse.com.tw/v1/opendata/t187ap04_L"
TPEX = "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap04_O"
CNA = "https://feeds.feedburner.com/rsscna/finance"
OFFICIAL = {"twse", "tpex", "mops"}
TICKER = re.compile(r"^[0-9]{4,6}$")
MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
TOPICS = {
    "filing_correction": ("更正", "重編", "補正"),
    "governance_change": ("財務主管", "會計主管", "稽核主管", "董事辭", "會計師"),
    "financing": ("增資", "借款", "公司債", "聯貸", "私募", "資金貸與"),
    "related_party": ("關係人", "關係企業", "子公司", "孫公司"),
    "credit_loss": ("信用損失", "呆帳", "逾期", "帳齡", "減損"),
    "revenue": ("營收", "營業收入", "訂單"),
    "investment": ("投資", "併購", "取得", "處分", "擴產"),
    "legal": ("訴訟", "裁罰", "判決", "違約", "起訴"),
    "clarification": ("澄清", "媒體報導"),
    "market_attention": ("注意交易", "處置", "注意股"),
    "inventory": ("存貨", "庫存", "跌價"),
    "outlook": ("展望", "預估", "預計", "財測"),
}
CASES = {
    "8084": ("2021Q4", "2023Q3"), "2358": ("2022Q4", "2023Q3"),
    "8927": ("2022Q4", "2025Q3"), "4132": ("2020Q4", "2020Q4"),
    "8935": ("2020Q4", "2023Q4"), "1806": ("2020Q3", "2024Q2"),
    "4950": ("2021Q3", "2023Q2"), "3191": ("2019Q2", "2019Q4"),
}


def utcnow():
    return datetime.now(timezone.utc).isoformat()


def digest(*parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def clean(value):
    return " ".join(unicodedata.normalize("NFKC", str(value or "")).split())


def parse_date(value):
    s = clean(value)
    m = re.fullmatch(r"(\d{3,4})[-/.年](\d{1,2})[-/.月](\d{1,2})日?", s)
    if m:
        y, mo, d = map(int, m.groups())
    elif re.fullmatch(r"\d{7,8}", s):
        y, mo, d = int(s[:-4]), int(s[-4:-2]), int(s[-2:])
    else:
        raise ValueError("invalid disclosure date")
    return date(y + 1911 if y < 1911 else y, mo, d)


def aware(value):
    dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("publication timestamp requires a timezone")
    return dt.astimezone(timezone.utc)


def published(day, clock=""):
    s = clean(clock)
    if s:
        if s.isdigit():
            s = s.zfill(6)
            s = f"{s[:2]}:{s[2:4]}:{s[4:]}"
        t = datetime.strptime(s, "%H:%M:%S" if s.count(":") == 2 else "%H:%M").time()
    else:
        # Date-only information becomes available at the end of its local day.
        t = datetime.strptime("23:59:59", "%H:%M:%S").time()
    return datetime.combine(parse_date(day), t, TZ).astimezone(timezone.utc).isoformat()


def safe_url(url):
    p = urlsplit(url)
    if p.scheme != "https" or not p.hostname or p.username or p.password:
        raise ValueError("source must have an HTTPS URL")
    return url


def ticker_check(ticker):
    if not TICKER.fullmatch(ticker):
        raise ValueError("invalid ticker")
    return ticker


def field(row, *keys):
    normalized = {clean(k).replace(" ", ""): v for k, v in row.items()}
    return next((normalized[clean(k).replace(" ", "")] for k in keys if clean(k).replace(" ", "") in normalized), "")


def event(source, ticker, title, text, timestamp, url, raw, *, precision="second", extent="metadata"):
    ticker_check(ticker)
    title, text = clean(title), clean(text)
    ts = aware(timestamp).isoformat()
    if not title:
        raise ValueError("missing headline")
    url = safe_url(url)
    # Cross-feed official event keys deliberately exclude the provider; observations
    # preserve each provider's raw version, so the original evidence is not lost.
    canonical = re.sub(r"[\W_]", "", title.casefold())
    key = digest("official" if source in OFFICIAL else "news", ticker, ts, canonical)
    category, metrics, _ = classify_material_event(title, text)
    topics = [k for k, words in TOPICS.items() if any(w in title+" "+text for w in words)]
    return {
        "id": digest(source, ticker, ts, title, text, url, raw),
        "event_key": key, "source": source, "ticker": ticker, "title": title,
        "text": text, "published_at": ts, "publication_precision": precision,
        "source_url": url, "text_extent": extent, "raw": raw,
        "category": category, "topics": topics, "related_metrics": metrics,
    }


class Store:
    """Research-only collections; do not overwrite serving financial snapshots."""
    def __init__(self, path=None):
        self.backend = os.getenv("DATASTORE_BACKEND", "sqlite").lower()
        if self.backend == "firestore":
            from google.cloud import firestore
            self.client = firestore.Client(project=os.getenv("GOOGLE_CLOUD_PROJECT") or None)
        elif self.backend == "sqlite":
            self.path = Path(path or os.getenv("TEMPORAL_DATABASE_PATH", "./data/temporal_research.sqlite3"))
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("CREATE TABLE IF NOT EXISTS records (kind TEXT, id TEXT, ticker TEXT, payload TEXT, PRIMARY KEY(kind,id))")
                db.execute("CREATE INDEX IF NOT EXISTS records_company ON records(kind,ticker)")
        else:
            raise ValueError("unsupported persistence backend")

    def put(self, kind, rows):
        if kind not in {"events", "coverage", "facts"}:
            raise ValueError("invalid collection")
        for row in rows:
            if len(json.dumps(row, ensure_ascii=False).encode()) > 800_000:
                raise ValueError("record exceeds safe document size")
        if self.backend == "firestore":
            for offset in range(0, len(rows), 300):
                batch = self.client.batch()
                for row in rows[offset:offset+300]:
                    ref = self.client.collection("fintrust_temporal_"+kind+"_v1").document(row["id"])
                    # Content-addressed observations; identical versions are idempotent.
                    batch.set(ref, row)
                batch.commit()
        else:
            with closing(sqlite3.connect(self.path, timeout=30)) as db, db:
                db.executemany("INSERT OR REPLACE INTO records VALUES (?,?,?,?)",
                    [(kind, x["id"], x["ticker"], json.dumps(x, ensure_ascii=False)) for x in rows])
        return len(rows)

    def read(self, kind, ticker):
        ticker_check(ticker)
        if self.backend == "firestore":
            from google.cloud.firestore_v1.base_query import FieldFilter
            return [x.to_dict() for x in self.client.collection("fintrust_temporal_"+kind+"_v1")
                    .where(filter=FieldFilter("ticker", "==", ticker)).stream()]
        with closing(sqlite3.connect(self.path)) as db:
            return [json.loads(x[0]) for x in db.execute(
                "SELECT payload FROM records WHERE kind=? AND ticker=?", (kind, ticker))]


def coverage(store, ticker, source, window, status, count, detail="", raw_sha256=None):
    row = {"id": digest(ticker, source, window, utcnow()), "ticker": ticker, "source": source,
           "window": window, "status": status, "count": count, "detail": detail[:500],
           "checked_at": utcnow(), "raw_sha256": raw_sha256}
    store.put("coverage", [row])
    return row


def get_bytes(url):
    # Fixed, server-owned endpoints only. No caller-controlled URL fetches.
    with httpx.Client(timeout=25, follow_redirects=False) as client:
        with client.stream("GET", url, headers={"User-Agent": "FinTrustResearch/1.0"}) as resp:
            resp.raise_for_status()
            raw = bytearray()
            for chunk in resp.iter_bytes():
                raw.extend(chunk)
                if len(raw) > 20_000_000:
                    raise ValueError("response size limit exceeded")
    return bytes(raw)


def daily_rows(raw, source, ticker):
    data = json.loads(raw)
    if not isinstance(data, list) or any(not isinstance(x, dict) for x in data):
        raise ValueError("unexpected feed schema")
    result = []
    for row in data:
        code = clean(field(row, "公司代號", "SecuritiesCompanyCode", "CompanyCode"))
        if not code:
            raise ValueError("unrecognized company code column")
        if code != ticker:
            continue
        clock = field(row, "發言時間", "Time")
        ts = published(field(row, "發言日期", "Date"), clock)
        title = field(row, "主旨", "Subject")
        desc = field(row, "說明", "Description")
        result.append(event(source, ticker, title, desc, ts, TWSE if source=="twse" else TPEX, row,
                            precision="second" if clock else "day", extent="full" if desc else "headline"))
    return result


def refresh_daily(store, ticker):
    ticker_check(ticker)
    out = []
    for source, url in [("twse", TWSE), ("tpex", TPEX)]:
        try:
            raw = get_bytes(url)
            rows = daily_rows(raw, source, ticker)
            store.put("events", rows)
            out.append(coverage(store, ticker, source, datetime.now(TZ).date().isoformat(),
                       "snapshot_only", len(rows), "Daily feed is not historical completeness.",
                       hashlib.sha256(raw).hexdigest()))
        except Exception as exc:
            out.append(coverage(store, ticker, source, datetime.now(TZ).date().isoformat(),
                       "failed", 0, type(exc).__name__))
    return out


def mops_rows(markup, ticker, month, *, annual_listing=False):
    """Month-scoped parse; fail rather than turn source failures into zero events."""
    if _is_blocked_by_source_text(markup):
        raise ValueError("MOPS blocked")
    tree = html.fromstring(markup)
    text = clean(tree.text_content())
    records, found_header, rejected, outside = [], False, 0, 0
    for table in tree.xpath("//table"):
        cols = None
        for tr in table.xpath("./tr|./thead/tr|./tbody/tr"):
            cells = [clean(x.text_content()) for x in tr.xpath("./th|./td")]
            if "主旨" in cells and any(x in cells for x in ("發言日期", "日期")):
                cols = (next(i for i,x in enumerate(cells) if x in ("發言日期","日期")),
                        next((i for i,x in enumerate(cells) if x in ("發言時間","時間")), None),
                        cells.index("主旨"))
                found_header = True
                continue
            if cols is None or not cells:
                continue
            di, ti, hi = cols
            try:
                ts = published(cells[di], cells[ti] if ti is not None else "")
                actual = aware(ts).astimezone(TZ).strftime("%Y-%m")
                if actual != month:
                    outside += 1
                    continue
                if not cells[hi]:
                    raise ValueError("empty headline")
                records.append(event("mops", ticker, cells[hi], "", ts,
                    "https://mopsov.twse.com.tw/mops/web/ajax_t05st01?"+urlencode({**_material_event_query_params(ticker,year=int(month[:4])),"month":month[5:]}),
                    {"cells": cells, "row_html": etree.tostring(tr,encoding="unicode")},
                    precision="second" if ti is not None and cells[ti] else "day", extent="headline"))
            except (ValueError, IndexError):
                rejected += 1
    if not found_header:
        if any(x in text for x in ("查無資料","查無所需資料","無符合條件")):
            return [], "source_reported_empty"
        raise ValueError("unrecognized MOPS listing")
    paging = bool(re.search(r"下一頁|下頁|goPage\s*\(|chgPage\s*\(|changePage\s*\(", markup, re.I))
    # Historical listing completeness is not asserted when pagination or malformed rows appear.
    return records, ("partial" if paging or rejected or (outside and not annual_listing) or not records else "listing_parsed")


def backfill_month(store, ticker, month):
    ticker_check(ticker)
    if not MONTH.fullmatch(month) or month > datetime.now(TZ).strftime("%Y-%m"):
        raise ValueError("invalid historical month")
    try:
        params = {**_material_event_query_params(ticker, year=int(month[:4])), "month": str(int(month[5:]))}
        markup = _mops_request(MOPS_MATERIAL_LISTING_URL, params=params, timeout_seconds=25)
        rows, status = mops_rows(markup, ticker, month)
        sha, locator = archive_raw(markup.encode(), "mops")
        for row in rows:
            row["raw_archive_sha256"], row["raw_archive_locator"] = sha, locator
        store.put("events", rows)
        return coverage(store, ticker, "mops", month, status, len(rows),
                        "Listing headlines; full detail and completeness need validation.",
                        hashlib.sha256(markup.encode()).hexdigest())
    except Exception as exc:
        return coverage(store, ticker, "mops", month, "failed", 0, type(exc).__name__)



def archive_raw(raw, source):
    """Content-addressed raw bytes. Local disk in research worker; optional GCS for production."""
    sha=hashlib.sha256(raw).hexdigest()
    bucket=os.getenv("TEMPORAL_RAW_GCS_BUCKET","").strip()
    key=f"temporal_raw/v1/{source}/{sha}"
    if bucket:
        from google.cloud import storage
        blob=storage.Client(project=os.getenv("GOOGLE_CLOUD_PROJECT") or None).bucket(bucket).blob(key)
        from google.api_core.exceptions import PreconditionFailed
        try:
            blob.upload_from_string(raw,if_generation_match=0)
        except PreconditionFailed:
            pass
        return sha,f"gs://{bucket}/{key}"
    if os.getenv("APP_ENV","").lower()=="production":
        raise RuntimeError("TEMPORAL_RAW_GCS_BUCKET required for durable production archive")
    root=Path(os.getenv("TEMPORAL_RAW_DIR","./data/temporal_raw"))
    target=root/source/sha
    target.parent.mkdir(parents=True,exist_ok=True)
    if not target.exists():
        with tempfile.NamedTemporaryFile(dir=target.parent,delete=False) as handle:
            handle.write(raw)
            temp=handle.name
        os.replace(temp,target)
    return sha,str(target)


def backfill_year(store,ticker,year):
    """One year listing per company, distributed to requested calendar months.

    Coverage remains explicitly partial when pagination or malformed rows occur.
    No empty month is called complete without an independent count reconciliation.
    """
    ticker_check(ticker)
    if not 2013<=year<=datetime.now(TZ).year:
        raise ValueError("unsupported year")
    months=[f"{year}-{m:02d}" for m in range(1,13)
            if f"{year}-{m:02d}"<=datetime.now(TZ).strftime("%Y-%m")]
    try:
        params={**_material_event_query_params(ticker,year=year),"month":"","b_date":"","e_date":""}
        markup=_mops_request(MOPS_MATERIAL_LISTING_URL,params=params,timeout_seconds=25)
        sha,locator=archive_raw(markup.encode(),"mops")
        results=[]
        for month in months:
            rows,status=mops_rows(markup,ticker,month,annual_listing=True)
            for row in rows:
                row["raw_archive_sha256"]=sha
                row["raw_archive_locator"]=locator
            store.put("events",rows)
            results.append(coverage(store,ticker,"mops",month,status,len(rows),
                        "Year listing; headline-only; historical count not reconciled.",sha))
        return results
    except Exception as exc:
        return [coverage(store,ticker,"mops",month,"failed",0,type(exc).__name__) for month in months]


def rss_rows(raw, ticker, aliases):
    root = etree.fromstring(raw, parser=etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False))
    if root.tag != "rss" or not root.xpath("./channel"):
        raise ValueError("unrecognized RSS schema")
    rows = []
    for item in root.xpath("./channel/item"):
        title, desc = item.findtext("title") or "", item.findtext("description") or ""
        # Alias matching is a candidate relation, not a verified entity label.
        if not any(a in clean(title+" "+desc) for a in aliases if len(a)>=2 and not a.isdigit()):
            continue
        dt = parsedate_to_datetime(item.findtext("pubDate") or "")
        if dt.tzinfo is None:
            raise ValueError("missing RSS timezone")
        link = item.findtext("link") or ""
        rows.append(event("cna_rss", ticker, title, desc, dt.isoformat(), link,
                          {"guid": item.findtext("guid"), "title": title, "description": desc, "link": link},
                          extent="rss_summary"))
    return rows


def refresh_cna(store, ticker, aliases):
    if os.getenv("TEMPORAL_CNA_NONCOMMERCIAL_OPT_IN", "").lower() != "true":
        return coverage(store,ticker,"cna_rss",datetime.now(TZ).date().isoformat(),"disabled",0,
                        "Requires explicit noncommercial RSS terms opt-in; not a history API.")
    try:
        raw = get_bytes(CNA)
        rows = rss_rows(raw, ticker, aliases)
        store.put("events", rows)
        return coverage(store,ticker,"cna_rss",datetime.now(TZ).date().isoformat(),"snapshot_only",len(rows),
                        "Alias candidate matches; no complete archive.",hashlib.sha256(raw).hexdigest())
    except Exception as exc:
        return coverage(store,ticker,"cna_rss",datetime.now(TZ).date().isoformat(),"failed",0,type(exc).__name__)


def ingest_news(store, source, records):
    """Authorized historical export adapter. No arbitrary URL requests or invented API credentials."""
    if source not in {"cna_licensed", "cnyes_licensed", "gdelt_gkg"}:
        raise ValueError("unsupported historical provider")
    rows = []
    for x in records:
        if not x.get("source_record_id") or not x.get("rights_basis"):
            raise ValueError("provider record id and rights basis required")
        # GKG timestamp is first observed by GDELT, not necessarily the publisher timestamp.
        ts = x["published_at"]
        if source == "gdelt_gkg":
            ts = max(aware(ts), aware(x["first_seen_at"])).isoformat()
        rows.append(event(source,x["ticker"],x["title"],x.get("text",""),ts,x["source_url"],x,
                          extent=x.get("text_extent","metadata")))
    return store.put("events",rows)


def ingest_facts(store, rows):
    """Accept archived FIRST submissions from the XBRL extraction worker, never latest-value fallback."""
    output = []
    for x in rows:
        ticker_check(x["ticker"])
        if x.get("source_kind") != "mops_xbrl" or x.get("version") != "first_verified" or x.get("is_demo"):
            raise ValueError("only verified original MOPS XBRL facts")
        if x.get("statement_scope") != "consolidated":
            raise ValueError("consolidated scope required")
        if not re.fullmatch(r"[a-f0-9]{64}", x["archive_sha256"]):
            raise ValueError("archive hash required")
        if not re.fullmatch(r"\d{4}Q[1-4]", x["period"]):
            raise ValueError("invalid period")
        if not math.isfinite(float(x["value"])) or not x.get("metric") or not x.get("unit"):
            raise ValueError("invalid numeric fact")
        if urlsplit(safe_url(x["source_url"])).hostname not in {"mops.twse.com.tw","mopsov.twse.com.tw"}:
            raise ValueError("official MOPS URL required")
        ts = aware(x["filed_at"]).isoformat()
        row = dict(x, filed_at=ts)
        row["id"] = digest(x["ticker"],x["period"],x["metric"],ts,x["archive_sha256"],x["unit"],x["value"])
        output.append(row)
    return store.put("facts",output)


def month_starts(cutoff, months):
    local = cutoff.astimezone(TZ).date()
    n = local.year * 12 + local.month - 1
    return [f"{v//12:04d}-{v%12+1:02d}" for v in range(n-months+1,n+1)]


def build_features(store, ticker, cutoff, months=24):
    """Point-in-time rows, no future records, preserve source absence as unknown."""
    cutoff = aware(cutoff)
    keys = month_starts(cutoff, months)
    events = [e for e in store.read("events",ticker) if aware(e["published_at"]) <= cutoff]
    facts = [f for f in store.read("facts",ticker) if aware(f["filed_at"]) <= cutoff]
    cov = store.read("coverage",ticker)
    # Detect conflicts only using observations available at each time step.
    conflicts = set()
    from app.services.temporal_text_features import features_asof
    timeline = []
    for month in keys:
        period_events = [e for e in events if aware(e["published_at"]).astimezone(TZ).strftime("%Y-%m")==month]
        unique = {}
        for e in period_events:
            key = e["event_key"]
            if key not in unique or len(e["text"]) > len(unique[key]["text"]):
                unique[key] = e
        counts = Counter(t for e in unique.values() for t in e["topics"])
        month_cov = [c for c in cov if c["window"]==month and c["source"]=="mops"]
        # An empty result is not complete unless independently reconciled.
        status = max(month_cov,key=lambda c:c["checked_at"])["status"] if month_cov else "not_collected"
        # At month end, carry forward only facts available then, not at the final cutoff.
        y,m=map(int,month.split("-"))
        next_month=datetime(y+(m==12),m%12+1,1,tzinfo=TZ)
        edge=min(cutoff,next_month.astimezone(timezone.utc)-timedelta(microseconds=1))
        versions = defaultdict(list)
        for f in facts:
            if aware(f["filed_at"]) <= edge:
                versions[(f["period"],f["metric"])].append(f)
        available = []
        for key, records in versions.items():
            signatures = {(float(f["value"]), f["unit"], f["archive_sha256"]) for f in records}
            if len(signatures) != 1:
                conflicts.add(key)
                continue
            available.append(min(records, key=lambda f: f["filed_at"]))
        latest={}
        for f in sorted(available,key=lambda f:(f["period"],f["filed_at"])):
            latest[(f["metric"],f["unit"])]=f
        timeline.append({"month":month,"mops_coverage":status,"event_count_observed":len(unique),
                         "official_count_observed":sum(e["source"] in OFFICIAL for e in unique.values()),
                         "news_count_observed":sum(e["source"] not in OFFICIAL for e in unique.values()),
                         "topic_counts_observed":{t:counts[t] for t in TOPICS},
                         "text_features": features_asof(events,edge),
                         "financial_indicators": calculate_archived_indicators(ticker,available),
                         "financial_facts":[{"metric":f["metric"],"value":f["value"],"unit":f["unit"],
                             "period":f["period"],"filed_at":f["filed_at"],"archive_sha256":f["archive_sha256"]}
                             for f in latest.values()]})
    return {"ticker":ticker,"cutoff":cutoff.isoformat(),"schema_version":"temporal-v2",
            "timeline":timeline,"conflicting_fact_keys":sorted(conflicts),
            "training_ready":False,
            "limitations":["Observed counts are lower bounds until coverage is independently reconciled.",
                           "News entity matches require review; historical archive authorization and labels are separate gates.",
                           "Numeric inputs require externally verified first-submission provenance."]}


def calculate_archived_indicators(ticker, facts):
    """Reuse the live XBRL calculation engine without downloading newer versions.

    Only canonical field codes from the existing CASES extractor, with one
    verified archive and a single currency per quarter, are eligible.
    """
    if not facts:
        return {"status":"missing","features":{}}
    by_period = defaultdict(list)
    for fact in facts:
        by_period[fact["period"]].append(fact)
    periods = []
    for period, rows in sorted(by_period.items()):
        hashes = {f["archive_sha256"] for f in rows}
        currencies = {f.get("currency") for f in rows}
        if len(hashes)!=1 or len(currencies)!=1 or None in currencies:
            continue
        if any(f.get("mapping_version") is None for f in rows):
            continue
        if len({f["mapping_version"] for f in rows}) != 1:
            continue
        periods.append({"period":period,"status":"available","scope":"cr","currency":next(iter(currencies)),
                        "sha":next(iter(hashes)),"version":"first_verified",
                        "values":{f["metric"]:float(f["value"]) for f in rows}})
    if not periods:
        return {"status":"unverified_mapping","features":{}}
    try:
        from app.services.live_query_worker import calculate_stage, cases_modules
        _,_,F = cases_modules()
        if any(f.get("mapping_version") != F.MAP_VERSION for f in facts):
            return {"status":"mapping_mismatch","features":{}}
        result = calculate_stage({"company":{"ticker":ticker},"period":periods[-1]["period"],"periods":periods})
    except (ImportError,OSError,ValueError,KeyError,TypeError,AttributeError,RuntimeError) as exc:
        return {"status":"calculation_unavailable","features":{},"error_type":type(exc).__name__}
    return {k:v for k,v in result.items() if k in {"status","period","basis","features","beneish","dechow",
                                                  "eight_features","source_lineage","mapping_version",
                                                  "absent_line_assumption","available_periods"}}
