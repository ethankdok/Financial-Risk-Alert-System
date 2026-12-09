"""Read-only integration of the supplied News-only RF7 research model."""
from __future__ import annotations
from functools import lru_cache
from pathlib import Path
from datetime import date, datetime, timedelta, timezone
import hashlib, io, json, math, os, re, time
from urllib.parse import urlsplit
import numpy as np
import pandas as pd
import joblib
from app.services.news_rf7_case import case_row

FEATURES=("negative_news_ratio","sentiment_mean","uncertainty_tone","litigious_tone",
          "risk_event_count","sentiment_change","sentiment_volatility")
SHA="9dfe281de23578e9cffb63cc0613daddb13b7313381957be9336131af278faf7"
MODEL_ID="news-rf7-20261209"
MIN_PEERS=5  # includes the target; operational display guardrail, not a statistical guarantee

def read_configured(path, limit):
    if not path: raise ValueError("not_configured")
    if path.startswith("gs://"):
        from google.cloud import storage
        bucket,key=path[5:].split("/",1)
        blob=storage.Client().bucket(bucket).blob(key)
        blob.reload()
        if blob.size is None or blob.size>limit: raise ValueError("size_limit")
        data=blob.download_as_bytes(if_generation_match=blob.generation)
    else:
        with Path(path).open("rb") as f: data=f.read(limit+1)
    if len(data)>limit: raise ValueError("size_limit")
    return data

@lru_cache(maxsize=2)
def load_model(path):
    raw=read_configured(path,2_000_000)
    if hashlib.sha256(raw).hexdigest()!=SHA: raise ValueError("model_hash_mismatch")
    # Only the exact team-supplied artifact is accepted, never client uploads.
    obj=joblib.load(io.BytesIO(raw))
    model=obj["model"]
    if tuple(obj["features"])!=FEATURES or list(model.classes_)!=[0,1]:
        raise ValueError("model_contract_mismatch")
    return model

def quarter_start(period):
    if not re.fullmatch(r"20\d{2}Q[1-4]",period): raise ValueError("invalid_period")
    return date(int(period[:4]),3*(int(period[-1])-1)+1,1)

def values(row):
    f=row["features"]
    if not isinstance(f,dict) or set(f)!=set(FEATURES): raise ValueError("feature_contract_mismatch")
    result=[]
    for k in FEATURES:
        v=f[k]
        if v is None: result.append(np.nan); continue
        if isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v):
            raise ValueError("invalid_feature")
        result.append(float(v))
    if all(np.isnan(result)): raise ValueError("all_features_missing")
    return result

def validate_row(r):
    if not re.fullmatch(r"\d{4,6}",r["ticker"]): raise ValueError("invalid_ticker")
    if not all(isinstance(r[k],str) and r[k].strip() for k in ("feature_spec_id","source_set_id")):
        raise ValueError("missing_provenance")
    if r.get("training_feature_parity_verified") is not True or r.get("coverage_verified") is not True:
        raise ValueError("unverified_features")
    start,end=date.fromisoformat(r["window_start"]),date.fromisoformat(r["window_end"])
    if start>end or end>=quarter_start(r["period"]) or end>datetime.now(timezone(timedelta(hours=8))).date(): raise ValueError("invalid_window")
    values(r)
    return r

@lru_cache(maxsize=2)
def load_snapshot(path,refresh_bucket):
    obj=json.loads(read_configured(path,20_000_000))
    if obj.get("model_id")!=MODEL_ID or obj.get("model_sha256")!=SHA or not isinstance(obj.get("rows"),list):
        raise ValueError("snapshot_contract_mismatch")
    valid,seen,invalid={},set(),0
    for r in obj["rows"]:
        try:
            r=validate_row(r)
            key=(r["ticker"],r["period"])
            if key in seen: raise ValueError("duplicate company-period")
            seen.add(key);valid[key]=r
        except (ValueError,TypeError,KeyError):
            invalid+=1
            if isinstance(r,dict) and isinstance(r.get("ticker"),str) and isinstance(r.get("period"),str):
                key=(r["ticker"],r["period"])
                seen.add(key);valid.pop(key,None)
    return valid,invalid

def predict(model, rows):
    return model.predict_proba(pd.DataFrame(rows,columns=FEATURES))[:,1]*100

def explain(model,x):
    """Exact 7-feature Shapley allocation relative to the fitted median vector.
    Not population TreeSHAP: 128 coalitions, fixed-reference replacement.
    """
    baseline=np.asarray(model.named_steps["fill"].statistics_,dtype=float)
    if baseline.shape!=(7,) or not np.isfinite(baseline).all(): raise ValueError("invalid_baseline")
    actual=np.where(np.isnan(x),baseline,x)
    masks=range(1<<7)
    matrix=np.array([np.where([(s>>i)&1 for i in range(7)],actual,baseline) for s in masks])
    v=predict(model,matrix)
    contrib=[]
    for i,k in enumerate(FEATURES):
        d=0.
        for s in masks:
            if s&(1<<i): continue
            n=s.bit_count()
            d+=math.factorial(n)*math.factorial(6-n)/math.factorial(7)*(v[s|(1<<i)]-v[s])
        contrib.append({"feature":k,"value":None if np.isnan(x[i]) else float(x[i]),
                        "reference_value":float(baseline[i]),"imputed":bool(np.isnan(x[i])),
                        "contribution":float(d)})
    return float(v[0]),float(v[-1]),sorted(contrib,key=lambda r:abs(r["contribution"]),reverse=True)

def group_key(r):
    return tuple(r[k] for k in ("industry_code","period","window_start","window_end","feature_spec_id","source_set_id"))

def rank(model,target,rows,score):
    # Same cohort + same method; only fully observed vectors enter ranking.
    if np.isnan(values(target)).any():
        return {"status":"unavailable","reason":"target_features_incomplete"}
    cohort=[r for r in rows if group_key(r)==group_key(target) and not np.isnan(values(r)).any()]
    n=len(cohort)
    if n<MIN_PEERS:
        return {"status":"unavailable","reason":"insufficient_peers","n":n}
    ps=predict(model,[values(r) for r in cohort])
    # Midrank percentile, descending competition rank; ties have equal rank.
    less=int(np.sum(ps<score-1e-9)); tied=int(np.sum(np.isclose(ps,score,atol=1e-9,rtol=0)))
    greater=n-less-tied
    return {"status":"available","n":n,"rank":greater+1,"ties":tied,
            "percentile":100*(less+.5*tied)/n,"median":float(np.median(ps)),
            "scope":"eligible_peer_sample","distribution":[float(x) for x in np.quantile(ps,[0,.25,.5,.75,1])]}

def display_score(raw):
    return 1.0 + 0.99 * float(raw)

def score_summary(row, raw):
    return {"ticker":row["ticker"],"period":row["period"],"status":"available",
            "model_id":MODEL_ID,"score":float(raw),"display_score":display_score(raw),
            "window_start":row["window_start"],"window_end":row["window_end"],
            "observed_features":int(np.isfinite(values(row)).sum()),"total_features":7,
            "score_kind":"uncalibrated_risk_proxy",
            "analysis_scope":row.get("analysis_scope","verified_snapshot")}

def watchlist_scores(tickers, period):
    quarter_start(period)
    tickers=list(dict.fromkeys(tickers))
    if not 1<=len(tickers)<=50 or any(not re.fullmatch(r"\d{4,6}",t) for t in tickers):
        raise ValueError("invalid_tickers")
    model_path=os.getenv("FINTRUST_RF7_MODEL_PATH","")
    snapshot_path=os.getenv("FINTRUST_RF7_SNAPSHOT_PATH","")
    missing=lambda t,reason: {"ticker":t,"period":period,"status":"unavailable","reason":reason}
    if not model_path or not snapshot_path:
        return {"period":period,"items":[missing(t,"research_data_not_configured") for t in tickers]}
    model=load_model(model_path)
    rows,_=load_snapshot(snapshot_path,int(time.monotonic()//60))
    found=[r for t in tickers if (r:=rows.get((t,period)) or case_row(t,period)) is not None]
    scored={r["ticker"]:score_summary(r,v) for r,v in zip(found,predict(model,[values(r) for r in found]))} if found else {}
    return {"period":period,"items":[scored.get(t,missing(t,"no_verified_feature_snapshot")) for t in tickers]}

def safe_evidence(row):
    out=[]
    items=row.get("evidence")
    if not isinstance(items,list): return out
    for e in items[:100]:
        if not isinstance(e,dict) or e.get("feature") not in FEATURES: continue
        url=e.get("source_url","")
        if not isinstance(url,str): continue
        parsed=urlsplit(url)
        if parsed.scheme!="https" or not parsed.hostname or parsed.username or parsed.password: continue
        try: day=date.fromisoformat(e.get("published_date",""))
        except (ValueError,TypeError): continue
        if not date.fromisoformat(row["window_start"])<=day<=date.fromisoformat(row["window_end"]): continue
        out.append({"feature":e["feature"],"published_date":day.isoformat(),
                    "publisher":str(e.get("publisher") or parsed.hostname)[:120],
                    "source_type":str(e.get("source_type") or "unspecified")[:40],
                    "title":str(e.get("title",""))[:240],"excerpt":str(e.get("excerpt",""))[:400],
                    "source_url":url,"event_type":str(e.get("event_type",""))[:80],
                    "amount_text":str(e.get("amount_text",""))[:100]})
    return out

def dashboard(ticker,period):
    model_path=os.getenv("FINTRUST_RF7_MODEL_PATH","")
    snapshot_path=os.getenv("FINTRUST_RF7_SNAPSHOT_PATH","")
    base={"model_id":MODEL_ID,"ticker":ticker,"period":period,"scope":"news_only",
          "research_status":"pilot","score_kind":"uncalibrated_risk_proxy"}
    if not model_path or not snapshot_path:
        return {**base,"status":"unavailable","reason":"research_data_not_configured"}
    model=load_model(model_path)
    rows,invalid=load_snapshot(snapshot_path,int(time.monotonic()//60))
    row=rows.get((ticker,period)) or case_row(ticker,period)
    if not row: return {**base,"status":"unavailable","reason":"no_verified_feature_snapshot"}
    x=values(row)
    ref,score,features=explain(model,x)
    return {**base,**score_summary(row,score),"baseline_score":ref,
            "industry":row.get("industry_name"),"window_start":row["window_start"],"window_end":row["window_end"],
            "feature_spec_id":row["feature_spec_id"],"source_set_id":row["source_set_id"],
            "observed_features":int(np.isfinite(x).sum()),"total_features":7,
            "explanation_method":"exact_fixed_median_shapley",
            "features":features,
            "company_name":row.get("company_name"),"record_count":row.get("record_count"),
            "feature_explanations":row.get("feature_explanations",{}),
            "evidence":safe_evidence(row),"evidence_scope":"linked_snapshot_records_only","invalid_snapshot_rows":invalid}
