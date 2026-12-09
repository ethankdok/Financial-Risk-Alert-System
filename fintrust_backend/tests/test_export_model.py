import json, random, sqlite3

import numpy as np
from fastapi import FastAPI
from fastapi.testclient import TestClient

from scripts import export_model as ex


def _fresh(root):
    random.seed(1)
    rows = ["ticker,target_quarter,y,industry"]
    (root / "events").mkdir(); (root / "details").mkdir()
    status = []
    for ind in ("08", "10", "20", "22"):
        for j in range(7):
            code = f"{ind}{j}0".rjust(4, "1")[:4]
            y = 1 if j == 0 else 0
            rows.append(f"{code},2020Q4,{y},{ind}")
            (root / "events" / code).mkdir(); (root / "details" / code).mkdir()
            evs = []
            for k in range(30 if y else 12):
                d = f"2020{random.randint(1, 9):02d}{random.randint(10, 28)}"
                btn = f"seq_no.value='{k}';spoke_time.value='100000';spoke_date.value='{d}';co_id.value='{code}';TYPEK.value='sii'"
                evs.append(dict(title="公告本公司為子公司背書保證", published_at=f"{d[:4]}-{d[4:6]}-{d[6:]}T10:00:00+08:00", raw_row=btn, source_url=""))
                (root / "details" / code / f"{d}100000_{k}.json").write_text(json.dumps(dict(
                    spoke_date=d, spoke_time="100000", seq_no=str(k),
                    text="主旨 公告本公司為子公司背書保證 說明 1.事實發生日:109/05/10 2.交易對象:甲公司 3.與公司關係:子公司 4.金額:新台幣 %d仟元 虧損 訴訟" % (random.randint(1000, 90000) * (3 if y else 1)))), encoding="utf-8")
            (root / "events" / code / "2020.json").write_text(json.dumps(evs, ensure_ascii=False), encoding="utf-8")
            status += [(f"mops:{code}:{yr}", "explicit_empty") for yr in range(2018, 2021)]
    (root / "cohort.csv").write_text("\n".join(rows), encoding="utf-8")
    with sqlite3.connect(root / "progress.sqlite3") as c:
        c.execute("CREATE TABLE jobs(key TEXT, status TEXT)")
        c.executemany("INSERT INTO jobs VALUES(?,?)", status)


def test_export_writes_models_scores_and_card(tmp_path, monkeypatch):
    fresh, out = tmp_path / "fresh", tmp_path / "out"
    fresh.mkdir()
    _fresh(fresh)
    res = ex.build(fresh, out)
    assert res["samples"] == 28 and set(res["models"]) == {"headline", "content"}
    for f in ("model_headline.joblib", "model_content.joblib", "model_card.json", "risk_scores.json"):
        assert (out / f).is_file()
    data = json.loads((out / "risk_scores.json").read_text(encoding="utf-8"))
    one = data["scores"][0]
    assert {"ticker", "industry", "headline"} <= set(one)
    assert any("content" in r for r in data["scores"])
    assert 0 <= one["headline"]["index"] <= 100 and one["headline"]["level"] in ("low", "medium", "elevated", "high")
    assert 0 <= one["headline"]["score"] <= 1 and 0 < one["headline"]["percentile"] <= 100
    # ranks inside one industry are a permutation 1..n
    ind = [r["headline"]["rank"] for r in data["scores"] if r["industry"] == "10"]
    assert sorted(ind) == list(range(1, len(ind) + 1))
    card = json.loads((out / "model_card.json").read_text(encoding="utf-8"))
    assert card["models"]["content"]["status"] == "experimental" and card["limitations"]

    import joblib
    b = joblib.load(out / "model_headline.joblib")["bundle"]
    assert b.importance.shape[0] == len(b.cols)

    # API serves the export and refuses when it is missing
    from app.routers import risk_ranking as rr
    app = FastAPI(); app.include_router(rr.router)
    monkeypatch.setenv("FINTRUST_RISK_EXPORT_DIR", str(out)); monkeypatch.delenv("INGESTION_API_TOKEN", raising=False)
    c = TestClient(app)
    r = c.get("/api/v1/research/risk/ranking", params=dict(industry="10", limit=3)).json()
    assert r["count"] == len(ind) and len(r["scores"]) == 3 and r["scores"][0]["headline"]["rank"] == 1 and r["disclaimer"]
    assert c.get("/api/v1/research/risk/companies/1100").status_code in (200, 404)
    assert c.get("/api/v1/research/risk/model-card").json()["version"] == ex.MODEL_VERSION
    monkeypatch.setenv("FINTRUST_RISK_EXPORT_DIR", str(tmp_path / "nothing"))
    assert c.get("/api/v1/research/risk/model-card").status_code == 503


def test_index_is_the_position_among_reference_scores():
    ref = [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0]
    assert ex.to_index(0.95, ref) == 90.0 and ex.to_index(0.0, ref) == 0.0 and ex.to_index(1.0, ref) == 95.0
    assert ex.to_index(0.5, ref) == 45.0 and ex.to_index(0.45, ref) == 40.0
    assert [ex.level_of(i) for i in (10, 50, 80, 95)] == ["low", "medium", "elevated", "high"]
