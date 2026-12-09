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
