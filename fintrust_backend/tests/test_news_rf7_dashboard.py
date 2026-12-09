import json
import numpy as np
import pandas as pd
from sklearn.pipeline import Pipeline
from sklearn.impute import SimpleImputer
from sklearn.ensemble import RandomForestClassifier
from app.services import news_rf7_dashboard as s

def model():
    rng=np.random.default_rng(7)
    X=pd.DataFrame(rng.normal(size=(50,7)),columns=s.FEATURES)
    y=(X.iloc[:,0]+X.iloc[:,1]>0).astype(int)
    return Pipeline([("fill",SimpleImputer(strategy="median")),("model",RandomForestClassifier(n_estimators=10,random_state=7,max_depth=3))]).fit(X,y)

def row(ticker="1234",**kwargs):
    return dict(ticker=ticker,period="2022Q4",industry_code="29",industry_name="electronic distribution",
        window_start="2021-10-01",window_end="2022-09-30",feature_spec_id="test",source_set_id="fixture",
        training_feature_parity_verified=True,coverage_verified=True,
        features=dict.fromkeys(s.FEATURES,0.5),**kwargs)

def test_exact_contributions():
    m=model()
    x=np.array([.3,-.4,.1,.02,2,np.nan,.4])
    ref,score,contrib=s.explain(m,x)
    assert abs(score-s.predict(m,[x])[0])<1e-8
    assert abs(ref+sum(f["contribution"] for f in contrib)-score)<1e-8
    assert next(f for f in contrib if f["feature"]=="sentiment_change")["contribution"]==0

def test_rank_comparable_and_ties():
    m=model();r=row();ps=[r]+[row(str(2000+i)) for i in range(4)]
    result=s.rank(m,r,ps,s.predict(m,[s.values(r)])[0])
    assert result["n"]==5 and result["rank"]==1 and result["percentile"]==50
    ps[-1]["source_set_id"]="different"
    assert s.rank(m,r,ps,s.predict(m,[s.values(r)])[0])["status"]=="unavailable"

def test_snapshot_no_future_and_missing():
    import pytest
    r=row()
    assert s.validate_row(r)==r
    r["window_end"]="2022-10-01"
    with pytest.raises(ValueError):s.validate_row(r)
    r=row();r["features"]=dict.fromkeys(s.FEATURES,None)
    with pytest.raises(ValueError):s.validate_row(r)
    r=row();r["coverage_verified"]=False
    with pytest.raises(ValueError):s.validate_row(r)

def test_missing_configuration(monkeypatch):
    monkeypatch.delenv("FINTRUST_RF7_MODEL_PATH",raising=False)
    monkeypatch.delenv("FINTRUST_RF7_SNAPSHOT_PATH",raising=False)
    assert s.dashboard("1234","2022Q4")["status"]=="unavailable"


def test_watchlist_uses_same_score(monkeypatch):
    m=model()
    first=row("1234")
    monkeypatch.setenv("FINTRUST_RF7_MODEL_PATH","fixture-model")
    monkeypatch.setenv("FINTRUST_RF7_SNAPSHOT_PATH","fixture-snapshot")
    monkeypatch.setattr(s,"load_model",lambda path:m)
    monkeypatch.setattr(s,"load_snapshot",lambda path,bucket:({("1234","2022Q4"):first},0))
    batch=s.watchlist_scores(["1234","5678","1234"],"2022Q4")["items"]
    single=s.dashboard("1234","2022Q4")
    assert len(batch)==2
    assert batch[0]["display_score"]==single["display_score"]
    assert batch[0]["display_score"]==1+0.99*single["score"]
    assert batch[1]["status"]=="unavailable" and "display_score" not in batch[1]

def test_evidence_source_and_cutoff():
    r=row()
    base={"feature":"risk_event_count","published_date":"2022-09-01","source_url":"https://example.com/a","publisher":"Fixture","source_type":"news"}
    r["evidence"]=[base,dict(base,published_date="2022-10-01"),dict(base,source_url="javascript:alert(1)")]
    records=s.safe_evidence(r)
    assert len(records)==1 and records[0]["publisher"]=="Fixture"
    assert records[0]["source_url"]=="https://example.com/a"


def test_selected_case_is_separate_and_has_actual_features(monkeypatch):
    import pytest
    from app.services.news_rf7_case import case_row
    case=case_row("3191","2019Q2")
    assert len(case["evidence"])==10 and case["record_count"]==10
    assert all(case["window_start"]<=e["published_date"]<=case["window_end"] for e in case["evidence"])
    assert set(case["features"])==set(s.FEATURES)
    assert all(np.isfinite(s.values(case)))
    with pytest.raises(ValueError):s.validate_row(case)
    assert case_row("3191","2027Q1") is None
    m=model()
    monkeypatch.setenv("FINTRUST_RF7_MODEL_PATH","fixture-model")
    monkeypatch.setenv("FINTRUST_RF7_SNAPSHOT_PATH","fixture-snapshot")
    monkeypatch.setattr(s,"load_model",lambda path:m)
    monkeypatch.setattr(s,"load_snapshot",lambda path,bucket:({},0))
    single=s.dashboard("3191","2019Q2")
    batch=s.watchlist_scores(["3191","2330"],"2019Q2")["items"]
    assert single["status"]=="available"
    assert single["analysis_scope"]=="selected_historical_records"
    assert batch[0]["analysis_scope"]==single["analysis_scope"]
    assert abs(single["display_score"]-batch[0]["display_score"])<1e-9
    assert len(single["features"])==7 and len(single["evidence"])==10
    assert len(single["feature_explanations"])==7
    assert batch[1]["status"]=="unavailable"
    assert s.dashboard("3191","2027Q1")["status"]=="unavailable"


def test_prospective_selected_case(monkeypatch):
    from app.services.news_rf7_case import case_row
    r=case_row("2330","2027Q1")
    assert r["analysis_scope"]=="selected_prospective_records"
    assert len(r["evidence"])==r["record_count"]==11
    assert all(r["window_start"]<=e["published_date"]<=r["window_end"]<"2027-01-01" for e in r["evidence"])
    assert set(r["features"])==set(s.FEATURES)
    assert all(np.isfinite(s.values(r)))
    assert abs(r["features"]["negative_news_ratio"]-1/11)<1e-12
    assert not r["coverage_verified"] and not r["training_feature_parity_verified"]
    monkeypatch.setenv("FINTRUST_RF7_MODEL_PATH","fixture-model")
    monkeypatch.setenv("FINTRUST_RF7_SNAPSHOT_PATH","fixture-snapshot")
    monkeypatch.setattr(s,"load_model",lambda path:model())
    monkeypatch.setattr(s,"load_snapshot",lambda path,bucket:({},0))
    a=s.dashboard("2330","2027Q1")
    b=s.watchlist_scores(["2330"],"2027Q1")["items"][0]
    assert a["status"]==b["status"]=="available"
    assert a["analysis_scope"]==b["analysis_scope"]=="selected_prospective_records"
    assert abs(a["display_score"]-b["display_score"])<1e-9
    assert abs(s.display_score(a["baseline_score"])+0.99*sum(f["contribution"] for f in a["features"])-a["display_score"])<1e-9
    assert len(a["evidence"])==11 and len(a["features"])==7
