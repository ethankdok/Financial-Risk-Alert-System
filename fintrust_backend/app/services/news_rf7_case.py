"""A bounded, source-linked historical case, separate from approved production snapshots.

Never treats a selected historical corpus as complete coverage or verified training parity.
The original model is used unchanged; this is a transparent input-to-output case check.
"""
from datetime import date
import statistics

TICKER="3191"
PERIOD="2019Q2"
START="2017-04-01"
END="2019-03-31"
SPLIT="2018-04-01"
# Titles and short factual summaries from public contemporaneous source records.
# Disclosure mirrors are identified as such, not represented as direct MOPS retrieval.
RECORDS=[
("2018-01-15","鉅亨網","disclosure","106年12月自結財務","公告自結財務及未來三個月預計現金收支。","https://news.cnyes.com/news/id/4017068","uncertainty_tone","財務資訊",""),
("2018-04-23","中央社","news","總經理及副董事長違反證交法一審遭判刑","報導先前內線交易案件的一審判決。","https://www.cna.com.tw/news/afe/201804230268.aspx","litigious_tone","法律事件",""),
("2018-05-15","MoneyDJ 理財網","disclosure","違反重大訊息申報規定遭處違約金","櫃買中心因未依規定期限公告判決而處以違約金。","https://www.moneydj.com/KMDJ/news/newsviewer.aspx?a=478da58b-7070-4cc5-9567-52cd400e4361","risk_event_count","申報裁處","新臺幣3萬元"),
("2018-08-21","MoneyDJ 理財網","disclosure","更正1至7月營收數據","因會計師認定子公司收入應列為停業單位損益，調整營收。","https://www.moneydj.com/KMDJ/news/newsviewer.aspx?a=c411136b-309f-43b6-a78d-72cd603fa026","risk_event_count","營收更正",""),
("2018-12-14","銀行證券資料庫","disclosure","107年11月自結財務","公告自結財務及銀行存款餘額。","https://www.1458.com.tw/newsD34028.html","sentiment_mean","財務資訊","銀行存款1,536.1萬元"),
("2019-01-15","銀行證券資料庫","disclosure","107年12月自結財務","公告自結財務及銀行存款餘額。","https://www.1458.com.tw/newsD37509.html","sentiment_mean","財務資訊","銀行存款2,960.7萬元"),
("2019-03-15","銀行證券資料庫","disclosure","108年2月自結財務","公告自結財務及銀行存款餘額。","https://www.1458.com.tw/newsD45156.html","sentiment_mean","財務資訊","銀行存款2,997.5萬元"),
("2019-03-21","銀行證券資料庫","disclosure","董事會決議私募國內可轉換公司債","董事會通過私募籌資安排。","https://www.1458.com.tw/newsD46899.html","sentiment_mean","籌資安排",""),
("2019-03-21","銀行證券資料庫","disclosure","董事會決議私募現金增資發行普通股","董事會通過私募普通股籌資安排。","https://www.1458.com.tw/newsD46897.html","sentiment_mean","籌資安排",""),
("2019-03-30","銀行證券資料庫","disclosure","依櫃買中心函公告公司財務狀況","依監理要求公告財務狀況及銀行存款。","https://www.1458.com.tw/newsD50793.html","sentiment_mean","財務資訊","銀行存款3,436.4萬元"),
]
POS=("成長","改善","獲利","回升","創新高")
NEG=("虧損","衰退","下滑","逾期","減損","違約","判刑","更正","裁罰")
UNC=("可能","預計","預估","不確定","尚未","擬","風險")
LAW=("訴訟","起訴","判決","法院","判刑","證交法","違約金","裁罰")
EVENT_TYPES={"法律事件","申報裁處","營收更正"}

def case_row(ticker,period):
    if (ticker,period)!=(TICKER,PERIOD):return None
    rows=[dict(zip(("published_date","publisher","source_type","title","excerpt","source_url","feature","event_type","amount_text"),r)) for r in RECORDS]
    assert all(START<=r["published_date"]<=END for r in rows)
    text=[r["title"]+" "+r["excerpt"] for r in rows]
    def tone(s):
        p=sum(w in s for w in POS);n=sum(w in s for w in NEG)
        return (p-n)/(p+n) if p+n else 0.
    scores=[tone(s) for s in text];N=len(scores)
    prior=[v for r,v in zip(rows,scores) if r["published_date"]<SPLIT]
    recent=[v for r,v in zip(rows,scores) if r["published_date"]>=SPLIT]
    neg=sum(x<0 for x in scores);unc=sum(any(w in s for w in UNC) for s in text);law=sum(any(w in s for w in LAW) for s in text)
    events=sum(r["event_type"] in EVENT_TYPES for r in rows)
    features={"negative_news_ratio":neg/N,"sentiment_mean":statistics.mean(scores),"uncertainty_tone":unc/N,"litigious_tone":law/N,"risk_event_count":events,"sentiment_change":statistics.mean(recent)-statistics.mean(prior) if prior and recent else None,"sentiment_volatility":statistics.pstdev(scores)}
    explanations={
      "negative_news_ratio":f"{neg} / {N} 則負面文字",
      "sentiment_mean":f"{sum(scores):.4f} / {N} 則文字情緒分數",
      "uncertainty_tone":f"{unc} / {N} 則含不確定語詞",
      "litigious_tone":f"{law} / {N} 則含法律相關語詞",
      "risk_event_count":f"{events} 則法律、申報裁處或營收更正事件",
      "sentiment_change":f"後12個月平均 {statistics.mean(recent):.4f} − 前12個月平均 {statistics.mean(prior):.4f}",
      "sentiment_volatility":f"{N} 則文字情緒分數的母體標準差",
    }
    return {"ticker":ticker,"period":period,"window_start":START,"window_end":END,"feature_spec_id":"selected-text-ratio-v1","source_set_id":"3191-public-records-2019q2-v1","analysis_scope":"selected_historical_records","company_name":"和進","training_feature_parity_verified":False,"coverage_verified":False,"features":features,"feature_explanations":explanations,"evidence":rows,"record_count":N}
