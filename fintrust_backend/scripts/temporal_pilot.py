"""Pilot only: same-source MOPS headline backtest on 8 project case/control pairs.
No external news or first-filing XBRL is claimed. Controls are provisional.
Run from fintrust_backend: python -m scripts.temporal_pilot
"""
from __future__ import annotations
import json, csv, time, math, os
from pathlib import Path
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timedelta
import numpy as np
from sklearn.base import clone
from sklearn.cluster import KMeans
from sklearn.compose import ColumnTransformer
from sklearn.impute import SimpleImputer
from sklearn.preprocessing import StandardScaler
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.decomposition import TruncatedSVD
from sklearn.pipeline import Pipeline,FeatureUnion
from sklearn.dummy import DummyClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.svm import SVC
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import accuracy_score,precision_score,recall_score,f1_score,roc_auc_score,average_precision_score,balanced_accuracy_score,confusion_matrix
from sklearn.model_selection import LeaveOneGroupOut
from app.services import temporal_research_pipeline as p
from app.services import temporal_text_features as t
from scripts.temporal_backfill import quarter_cutoff

# Same broad industry; historical classification and negative labels provisional.
PAIRS=[("8084","8096","電子通路"),("2358","9921","其他"),
       ("8927","8931","油電燃氣"),("4132","6549","生技醫療／興櫃"),
       ("8935","8938","其他"),("1806","1809","玻璃陶瓷"),
       ("4950","8928","其他"),("3191","3229","電子零組件")]

def fetch(job):
    code,year,months=job
    store=p.Store("data/pilot.sqlite3")
    result=p.backfill_year(store,code,year)
    statuses={r["window"]:r["status"] for r in result}
    # Fallback monthly only if year listing is incomplete, budget capped.
    for month in months:
        if statuses.get(month)=="partial":
            p.backfill_month(store,code,month)
            time.sleep(1)
    time.sleep(1)
    print("FETCH",code,year,dict(Counter(r["status"] for r in result)),flush=True)
    return code,year,statuses

def model_metrics(y,prob):
    pred=(prob>=.5).astype(int)
    return dict(accuracy=accuracy_score(y,pred),balanced_accuracy=balanced_accuracy_score(y,pred),
      precision=precision_score(y,pred,zero_division=0),recall=recall_score(y,pred,zero_division=0),
      f1=f1_score(y,pred,zero_division=0),roc_auc=roc_auc_score(y,prob),
      pr_auc_ap=average_precision_score(y,prob),confusion_matrix=confusion_matrix(y,pred,labels=[0,1]).tolist())

def main():
    out=Path("data/pilot");out.mkdir(parents=True,exist_ok=True)
    store=p.Store("data/pilot.sqlite3")
    jobs={}
    samples=[]
    for pos,neg,industry in PAIRS:
        q=p.CASES[pos][0]; cut=quarter_cutoff(q)
        for code,y in [(pos,1),(neg,0)]:
            samples.append(dict(ticker=code,y=y,pair=pos,industry=industry,target=q,cutoff=cut.isoformat()))
            for m in p.month_starts(cut,12):
                jobs.setdefault((code,int(m[:4])),[]).append(m)
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(fetch,[(c,y,m) for (c,y),m in jobs.items()]))
    records=[]; raw=[]
    for s in samples:
        cut=p.aware(s["cutoff"]); months=p.month_starts(cut,12)
        events=[r for r in store.read("events",s["ticker"]) if r["source"]=="mops" and p.aware(r["published_at"])<=cut and p.aware(r["published_at"]).astimezone(p.TZ).strftime("%Y-%m") in months]
        events=t.dedup(events)
        history=store.read("coverage",s["ticker"])
        coverage={r["window"]:r["status"] for r in sorted(history,key=lambda x:x["checked_at"]) if r["source"]=="mops"}
        observed=[coverage.get(m,"missing") for m in months]
        # Strict: no failed, partial or unknown months. Explicit official no-data response may be accepted; unrecognized empty pages are not.
        eligible=all(x in {"listing_parsed","source_reported_empty"} for x in observed) and bool(events)
        rec={**s,"eligible":eligible,"coverage":dict(zip(months,observed)),"event_count":len(events)}
        features={}
        for n in (90,180,365):
            subset=[e for e in events if p.aware(e["published_at"])>cut-timedelta(days=n)]
            a=t.aggregate(subset)
            features[f"negative_{n}"]=a["official_negative_ratio"]
            features[f"risk_{n}"]=a["risk_event_count"]
            features[f"count_{n}"]=len(subset)
            for topic in p.TOPICS:
                features[f"{topic}_{n}"]=sum(topic in e["topics"] for e in subset)
        rec["features"]=features
        # Remove issuer names where available, stock codes, dates and numeric tokens.
        import re
        rec["text"]=" ".join(re.sub(r"\d+","NUM",e["title"]) for e in events)
        raw.extend({k:v for k,v in e.items() if k!="raw"} for e in events)
        records.append(rec)
    (out/"events.jsonl").write_text("".join(json.dumps(x,ensure_ascii=False)+"\n" for x in raw))
    (out/"panel.json").write_text(json.dumps(records,ensure_ascii=False,indent=2))
    good_pairs={pos for pos,_,_ in PAIRS if len([r for r in records if r["pair"]==pos and r["eligible"]])==2}
    rows=[r for r in records if r["pair"] in good_pairs]
    report={"scope":"MOPS headlines only; 12 months; provisional controls; retrospective paired pilot",
            "eligible_pairs":len(good_pairs),"all_samples":len(records),"events":len(raw),
            "coverage":{r["ticker"]:dict(Counter(r["coverage"].values())) for r in records},"metrics":{}}
    if len(good_pairs)>=3:
        y=np.array([r["y"] for r in rows]); groups=np.array([r["pair"] for r in rows])
        X=np.array([[v if v is not None else np.nan for v in r["features"].values()] for r in rows],dtype=float)
        texts=[r["text"] for r in rows]
        classifiers={"dummy":DummyClassifier(strategy="prior"),"LR":LogisticRegression(C=.2,class_weight="balanced",max_iter=1000),
          "SVM":SVC(C=.5,kernel="linear",probability=False,class_weight="balanced"),
          "RF":RandomForestClassifier(n_estimators=200,max_depth=2,min_samples_leaf=2,class_weight="balanced",random_state=42)}
        for variant in ("event","event_cluster","event_tfidf"):
            for name,clf in classifiers.items():
                if name=="dummy" and variant!="event":continue
                scores=np.zeros(len(y))
                for tr,te in LeaveOneGroupOut().split(X,y,groups):
                    prep=Pipeline([("impute",SimpleImputer(strategy="median",keep_empty_features=True)),("scale",StandardScaler())])
                    a,b=prep.fit_transform(X[tr]),prep.transform(X[te])
                    if variant=="event_cluster":
                        cluster=KMeans(n_clusters=2,random_state=42,n_init=10).fit(a)
                        a,b=np.c_[a,cluster.transform(a)],np.c_[b,cluster.transform(b)]
                    if variant=="event_tfidf":
                        vect=TfidfVectorizer(analyzer="char",ngram_range=(2,3),min_df=2,max_features=500)
                        try:
                            u=vect.fit_transform([texts[i] for i in tr]);v=vect.transform([texts[i] for i in te])
                            if u.shape[1]>=2:
                                svd=TruncatedSVD(n_components=min(3,u.shape[1]-1,len(tr)-1),random_state=42)
                                a,b=np.c_[a,svd.fit_transform(u)],np.c_[b,svd.transform(v)]
                        except ValueError:pass
                    m=clone(clf).fit(a,y[tr])
                    if hasattr(m,"predict_proba"):scores[te]=m.predict_proba(b)[:,1]
                    else:scores[te]=1/(1+np.exp(-np.clip(m.decision_function(b),-50,50)))
                report["metrics"][variant+"_"+name]=model_metrics(y,scores)
    else:
        report["blocked"]="Fewer than 3 pairs meet coverage gate; no supervised metric."
    (out/"metrics.json").write_text(json.dumps(report,ensure_ascii=False,indent=2))
    print("PILOT_REPORT="+json.dumps(report,ensure_ascii=False),flush=True)

if __name__=="__main__":main()
