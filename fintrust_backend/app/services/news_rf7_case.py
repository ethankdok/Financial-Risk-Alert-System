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

# Source-linked selected records as of 2026-12-09; no 2027 information is used.
# Corporate releases and a disclosure mirror are distinguished from news.
PROSPECTIVE_RECORDS=[
("2025-02-10","台積公司","corporate_release","2025年1月營收與地震影響說明","地震影響部分生產中晶圓，估計第一季地震損失53億元。","https://pr.tsmc.com/chinese/news/3204","sentiment_mean","營運資訊","53億元"),
("2025-03-10","中央社","news","2月營收創歷年同期新高","營收2600.09億元，月減11.3%，年增43.1%。","https://www.cna.com.tw/news/afe/202503100126.aspx","sentiment_mean","營收資訊","2600.09億元"),
("2025-04-17","中央社","news","法說會說明關稅影響及營運展望","關稅政策存在不確定性，公司預估全年美元營收成長接近25%。","https://www.cna.com.tw/news/afe/202504170171.aspx","uncertainty_tone","營運展望",""),
("2025-07-13","中央社","news","法說會聚焦關稅、匯率及全球布局","報導關注關稅匯率及預計量產時程。","https://www.cna.com.tw/news/afe/202507130111.aspx","uncertainty_tone","營運展望",""),
("2025-11-11","台積公司","corporate_release","董事會決議","核准2025年第三季營業報告書及財務報表。","https://pr.tsmc.com/chinese/news/3270","sentiment_mean","董事會決議",""),
("2026-07-16","台積公司","corporate_release","2026年第二季營運結果","第二季營收年增36%，第三季營收預計446至458億美元。","https://pr.tsmc.com/chinese/news/3326","uncertainty_tone","營運展望",""),
("2026-09-10","中央社","news","8月營收再創歷史新高","8月自結營收5148.06億元，市場需求強勁。","https://www.cna.com.tw/news/afe/202609100137.aspx","sentiment_mean","營收資訊","5148.06億元"),
("2026-10-08","中央社","news","9月營收創同期新高","9月營收5118.57億元，較上月小幅下滑0.6%。","https://www.cna.com.tw/news/afe/202610080157.aspx","sentiment_mean","營收資訊","5118.57億元"),
("2026-10-15","台積公司","corporate_release","2026年第三季營運結果","第三季稅後純益7630.6億元，每股盈餘29.43元。","https://pr.tsmc.com/chinese/news/3346","sentiment_mean","營運資訊","29.43元/股"),
("2026-11-10","Goodinfo（重大訊息轉載）","disclosure","2026年10月營收報告","公告10月營收5868.9億元。","https://goodinfo.tw/tw/StockAnnounceDetail.asp?CLAIM_TIME=2026%2F11%2F10+13%3A45%3A22&STOCK_ID=2330&SUBJECT=%E5%8F%B0%E7%A9%8D%E5%85%AC%E5%8F%B82026%E5%B9%B410%E6%9C%88%E7%87%9F%E6%94%B6%E5%A0%B1%E5%91%8A","sentiment_mean","營收資訊","5868.9億元"),
("2026-11-10","中央社","news","董事會核准資本預算","核准約1.34兆元資本預算，用於建廠與擴充產能。","https://www.cna.com.tw/news/afe/202611100332.aspx","sentiment_mean","資本支出","約1.34兆元"),
]

POS=("成長","改善","獲利","回升","創新高")
NEG=("虧損","衰退","下滑","逾期","減損","違約","判刑","更正","裁罰")
UNC=("可能","預計","預估","不確定","尚未","擬","風險")
LAW=("訴訟","起訴","判決","法院","判刑","證交法","違約金","裁罰")
EVENT_TYPES={"法律事件","申報裁處","營收更正"}

def case_row(ticker,period):
    if (ticker,period)==(TICKER,PERIOD):
        records,start,end,split,name,scope,source=RECORDS,START,END,SPLIT,"和進","selected_historical_records","3191-public-records-2019q2-v1"
    elif (ticker,period)==("2330","2027Q1"):
        records,start,end,split,name,scope,source=PROSPECTIVE_RECORDS,"2025-01-01","2026-12-09","2026-01-01","台積電","selected_prospective_records","2330-public-records-2027q1-20261209-v1"
    else:return None
    rows=[dict(zip(("published_date","publisher","source_type","title","excerpt","source_url","feature","event_type","amount_text"),r)) for r in records]
    assert all(start<=r["published_date"]<=end for r in rows)
    text=[r["title"]+" "+r["excerpt"] for r in rows]
    def tone(s):
        p=sum(w in s for w in POS);n=sum(w in s for w in NEG)
        return (p-n)/(p+n) if p+n else 0.
    scores=[tone(s) for s in text];N=len(scores)
    prior=[v for r,v in zip(rows,scores) if r["published_date"]<split]
    recent=[v for r,v in zip(rows,scores) if r["published_date"]>=split]
    neg=sum(x<0 for x in scores);unc=sum(any(w in s for w in UNC) for s in text);law=sum(any(w in s for w in LAW) for s in text)
    events=sum(r["event_type"] in EVENT_TYPES for r in rows)
    features={"negative_news_ratio":neg/N,"sentiment_mean":statistics.mean(scores),"uncertainty_tone":unc/N,"litigious_tone":law/N,"risk_event_count":events,"sentiment_change":statistics.mean(recent)-statistics.mean(prior) if prior and recent else None,"sentiment_volatility":statistics.pstdev(scores)}
    explanations={
      "negative_news_ratio":f"{neg} / {N} 則負面文字",
      "sentiment_mean":f"{sum(scores):.4f} / {N} 則文字情緒分數",
      "uncertainty_tone":f"{unc} / {N} 則含不確定語詞",
      "litigious_tone":f"{law} / {N} 則含法律相關語詞",
      "risk_event_count":f"{events} 則法律、申報裁處或營收更正事件",
      "sentiment_change":f"近期平均 {statistics.mean(recent):.4f} − 前期平均 {statistics.mean(prior):.4f}",
      "sentiment_volatility":f"{N} 則文字情緒分數的母體標準差",
    }
    return {"ticker":ticker,"period":period,"window_start":start,"window_end":end,"feature_spec_id":"selected-text-ratio-v1","source_set_id":source,"analysis_scope":scope,"company_name":name,"training_feature_parity_verified":False,"coverage_verified":False,"features":features,"feature_explanations":explanations,"evidence":rows,"record_count":N}
