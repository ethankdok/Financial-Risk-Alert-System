import json
from datetime import datetime, timezone
import pytest

from app.services import temporal_research_pipeline as p


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("DATASTORE_BACKEND", "sqlite")
    return p.Store(tmp_path / "research.sqlite3")


def test_disclosure_date_not_fact_date():
    raw = json.dumps([{"公司代號":"8084","主旨 ":"應收帳款公告","發言日期":"1100913",
                       "發言時間":"90000","事實發生日":"1100831","說明":"逾期帳款"}]).encode()
    row = p.daily_rows(raw,"twse","8084")[0]
    assert row["published_at"] == "2021-09-13T01:00:00+00:00"
    assert row["raw"]["事實發生日"] == "1100831"
    assert "credit_loss" in row["topics"]


def test_mops_month_and_source_error():
    markup = """<table><tr><th>發言日期</th><th>發言時間</th><th>主旨</th></tr>
    <tr><td>110/09/13</td><td>09:00:00</td><td>應收帳款公告</td></tr></table>"""
    rows,status=p.mops_rows(markup,"8084","2021-09")
    assert len(rows)==1 and status=="listing_parsed"
    assert p.mops_rows(markup,"8084","2021-08")[1]=="partial"
    with pytest.raises(ValueError):
        p.mops_rows("<html>server error</html>","8084","2021-09")


def fact(**kwargs):
    return dict({"ticker":"8084","period":"2021Q2","metric":"receivables",
                 "value":123.0,"unit":"TWD","source_kind":"mops_xbrl","version":"first_verified",
                 "filed_at":"2021-08-13T12:00:00+08:00",
                 "statement_scope":"consolidated","archive_sha256":"a"*64,
                 "source_url":"https://mops.twse.com.tw/mops/"},**kwargs)


def test_no_future_facts_and_cross_provider_dedup(store):
    ts="2021-09-13T09:00:00+08:00"
    a=p.event("mops","8084","逾期帳款","","2021-09-13T09:00:00+08:00",p.TWSE,{"a":1})
    b=p.event("twse","8084","逾期帳款","逾期金額",ts,p.TWSE,{"b":1})
    future=p.event("twse","8084","更正","", "2021-10-01T09:00:00+08:00",p.TWSE,{})
    store.put("events",[a,b,future])
    store.put("events",[a])
    assert len(store.read("events","8084"))==3
    p.ingest_facts(store,[fact(),fact(period="2021Q3",filed_at="2021-11-13T09:00:00+08:00",value=999)])
    result=p.build_features(store,"8084","2021-09-30T23:59:59+08:00",3)
    assert result["timeline"][0]["financial_facts"]==[]
    assert result["timeline"][1]["financial_facts"][0]["value"]==123
    assert result["timeline"][2]["event_count_observed"]==1
    assert result["timeline"][2]["financial_facts"][0]["period"]=="2021Q2"
    assert result["timeline"][2]["mops_coverage"]=="not_collected"
    assert result["training_ready"] is False


def test_reject_latest_demo_naive_and_conflicts(store):
    for row in [fact(version="latest"),fact(is_demo=True),fact(filed_at="2021-08-13T12:00:00")]:
        with pytest.raises(ValueError):
            p.ingest_facts(store,[row])
    p.ingest_facts(store,[fact(),fact(value=999,archive_sha256="b"*64)])
    result=p.build_features(store,"8084","2021-09-30T23:59:59+08:00",1)
    assert result["conflicting_fact_keys"]
    assert result["timeline"][0]["financial_facts"]==[]


def test_rss_and_licensed_gkg_timestamp(store):
    raw=b'<rss><channel><item><title>Example Corp earnings</title><description>Results</description><link>https://www.cna.com.tw/news/a/1.aspx</link><pubDate>Mon, 13 Sep 2021 09:00:00 +0800</pubDate></item></channel></rss>'
    assert len(p.rss_rows(raw,"8084",["Example Corp"]))==1
    assert not p.rss_rows(raw,"8084",["Another company"])
    p.ingest_news(store,"gdelt_gkg",[{"ticker":"8084","title":"Example","source_url":"https://example.com/news",
       "source_record_id":"gkg-1","rights_basis":"metadata","published_at":"2021-09-13T00:00:00Z",
       "first_seen_at":"2021-09-14T00:00:00Z"}])
    assert p.build_features(store,"8084","2021-09-13T23:00:00Z",1)["timeline"][0]["news_count_observed"]==0
