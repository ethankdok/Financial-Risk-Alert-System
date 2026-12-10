"""Browser regression for future mode, historical isolation, watchlist, and eligibility.
Uses synthetic fixture data only; real export checks are performed locally.
"""
import json
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from threading import Thread
from playwright.sync_api import sync_playwright

class Handler(SimpleHTTPRequestHandler):
    def log_message(self,*args): pass

row={"ticker":"9001","target_quarter":"2027Q1","analysis_mode":"prospective","as_of":"2026-12-10","cutoff":"2026-12-10T05:41:38+08:00","preliminary":True,"seen_in_training":False,"eligible":True,"n_events":427,"headline":{"index":33.1,"level":"low","drivers":[{"feature":"w365_topic_financing","push":.001,"value":9}]},"content":None,"evidence":[{"title":"測試公告","published_at":"2026-11-26T15:51:56+08:00","source_url":"https://mops.twse.com.tw/"}]}

# Deliberately unsorted synthetic features. Maximum 0.0015, 10% threshold 0.00015.
def feature_fixture():
    keys=["w365_topic_financing","w90_n","bd_w30_n_amounts","unknown_model_signal","w30_n","w365_risk_event_count","w90_topic_legal","w30_topic_related_party","w90_topic_financing","w365_n","w30_topic_legal","risk_event_count","w90_topic_revenue","w365_topic_investment","w180_n"]
    boundary=.00015
    pushes=[.0015,-.0009,.0012,-.0008,.0007,-.0006,.0005,-.0004,.0003,-.0002,boundary,-boundary,.00014,-.0001,0]
    rows=[dict(feature=k,value=None if i==2 else i+1,typical=None if i==3 else i+2,push=p,importance=1-i/20) for i,(k,p) in enumerate(zip(keys,pushes))]
    return list(reversed(rows))


def semantic_fixture(empty=False):
    labels=[("filing_correction","財報更正與重編","Restated or corrected filings"),("governance_change","治理異動","Governance changes"),("financing","融資活動","Financing"),("related_party","關係人交易","Related parties"),("credit_loss","信用損失","Credit losses"),("legal","訴訟裁罰","Legal disputes"),("inventory","存貨異常","Inventory"),("outlook","營運展望","Outlook")]
    axes=[]
    for i,(key,zh,en) in enumerate(labels):
        n=5 if i==0 and not empty else 0
        matches=[{"title":"公告本公司董事會決議"+("長標題"*30 if j==0 else str(j))+" <img src=x onerror=alert(1)>","published_at":"2026-11-26T15:51:56+08:00","source_url":"https://mops.twse.com.tw/mops/web/t05st01" if j==0 else None,"similarity":.844-j*.02} for j in range(3)] if n else []
        axes.append(dict(axis=key,label_zh=zh,label_en=en,similarity_90=.612,similarity_365=None if i==7 else (.844 if n else .45),n_close=n,matches=matches))
    return dict(model="BAAI/bge-small-zh-v1.5",threshold=.7,windows=[90,365],n_titles=143,axes=axes)

row["headline"]["features"]=feature_fixture()
row["semantic"]=semantic_fixture()
row["headline"]["features"].append(dict(feature="missing_feature",value=None,typical=None,push=0,importance=0))
row["evidence"].append(dict(title="另一則公告",published_at="2026-11-25T12:00:00+08:00",source_url="https://mops.twse.com.tw/"))
historical={"ticker":"9001","target_quarter":"2021Q4","cutoff":"2021-09-30T23:59:59+08:00","headline":{"index":93.4,"level":"elevated","drivers":[]},"content":{"index":97.6,"level":"high","drivers":[]}}
historical["headline"]["features"]=feature_fixture()
historical["content"]["features"]=[dict(feature="bd_w90_n_amounts",value=4,typical=2,push=-.00009,importance=.8)]
server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
Thread(target=server.serve_forever,daemon=True).start()
base=f"http://127.0.0.1:{server.server_port}"
def main():
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True,args=["--no-sandbox"])
        page=browser.new_page(viewport={"width":375,"height":812},reduced_motion="reduce")
        errors=[];page.on("pageerror",lambda e:errors.append(str(e)))
        page.add_init_script("const NativeDate=Date; Date.now=()=>NativeDate.parse('2026-12-10T05:45:00+08:00')")
        polls={"count":0,"cancelled":False}
        def route(r):
            u=r.request.url
            if not u.startswith(base):return r.abort()
            if "/api/research/risk/forecast/9005/jobs" in u:
                polls.update(count=0,cancelled=False)
                return r.fulfill(json={"success":True,"data":{"job_id":"a"*32,"status":"queued","stage":"queued"}})
            if "/api/research/risk/forecast/jobs/" in u:
                if u.endswith("/cancel"):
                    polls["cancelled"]=True
                    return r.fulfill(json={"success":True,"data":{"status":"cancelled"}})
                polls["count"]+=1
                n=polls["count"]
                data={"job_id":"a"*32,"status":"running","stage":"fetching" if n<5 else "scoring" if n<9 else "saving"}
                if n>=12:data={"status":"completed","record":{**row,"ticker":"9005"},"from_store":False}
                return r.fulfill(json={"success":True,"data":data})
            if "/api/research/risk/forecast/9008" in u:return r.fulfill(json={"success":True,"data":{"status":"completed","record":{**row,"ticker":"9008","semantic":None},"from_store":True}})
            if "/api/research/risk/forecast/9009" in u:return r.fulfill(json={"success":True,"data":{"status":"completed","record":{**row,"ticker":"9009","semantic":semantic_fixture(True)},"from_store":True}})
            if "/api/research/risk/forecast/9010" in u:return r.fulfill(json={"success":True,"data":{"status":"completed","record":{**{k:v for k,v in row.items() if k!="semantic"},"ticker":"9010"},"from_store":True}})
            if "/api/research/risk/forecast/9006" in u:return r.fulfill(json={"success":True,"data":{"status":"completed","record":{**row,"ticker":"9006","headline":{k:v for k,v in row["headline"].items() if k!="features"}},"from_store":True}})
            if "/api/research/risk/forecast/9007" in u:return r.fulfill(json={"success":True,"data":{"status":"completed","record":{**row,"ticker":"9007","headline":{**row["headline"],"features":[dict(feature="w30_n",value=1,typical=2,push=.0001,importance=1),dict(feature="w90_n",value=2,typical=1,push=-.00001,importance=.5)]}},"from_store":True}})
            if "/api/research/risk/forecast/9001" in u:return r.fulfill(json={"success":True,"data":{"status":"completed","record":row,"from_store":True}})
            if "/api/research/risk/forecast/9002" in u:return r.fulfill(json={"success":True,"data":{"status":"completed","record":{**row,"ticker":"9002","eligible":False,"headline":None,"reason":"incomplete"}}})
            if "/api/research/risk/forecast/9003" in u:return r.fulfill(json={"success":True,"data":{"status":"completed","record":{**row,"ticker":"9003","seen_in_training":True}}})
            if "/api/research/risk/forecast/9004" in u:return r.fulfill(status=404,json={"success":False})
            if "/api/research/risk/companies/9001" in u:return r.fulfill(json={"success":True,"data":{"scores":[historical]}})
            if "/api/research/risk/model-card" in u:return r.fulfill(json={"success":True,"data":{"metrics":None}})
            if "/api/" in u:return r.fulfill(json={"success":True,"data":{"companies":[]}})
            return r.continue_()
        page.route("**/*",route)
        page.goto(base+"/financial-risk-forecast.html?ticker=9001")
        page.locator(".radar-level").first.wait_for()
        assert page.locator("#ft-radar-mode").input_value()=="prospective"
        assert page.locator(".radar-level").all_text_contents()==["未見明顯異常訊號"]
        assert page.get_by_text("截至 2026-12-10 的初步預警").count()==1
        assert page.locator(".radar-secondary").count()==0
        details=page.locator(".radar-feature-details")
        assert details.count()==1 and details.get_attribute("open") is None
        details.locator(":scope > summary").click()
        assert details.locator(".radar-feature-item").count()==12
        assert details.locator('[data-feature="bd_w30_n_amounts"]').get_by_text("公告內文",exact=True).count()==1
        assert "—" in details.locator('[data-feature="bd_w30_n_amounts"]').inner_text()
        assert "—" in details.locator('[data-feature="unknown_model_signal"]').inner_text()
        assert details.locator('[data-feature="unknown_model_signal"]').get_by_text("unknown_model_signal",exact=True).count()==1
        assert details.locator(".radar-feature-group-title").all_text_contents()==["近 30 天","近 90 天","近 365 天","其他"]
        assert details.locator('[data-feature="w30_topic_legal"] .radar-feature-raises').count()==1
        assert details.locator('[data-feature="risk_event_count"] .radar-feature-lowers').count()==1
        assert details.locator(".radar-feature-minor").count()==0
        assert details.locator('[data-feature="w365_topic_financing"] .radar-feature-track i').evaluate("(e)=>parseFloat(e.style.width)")==100
        details.get_by_role("button",name="顯示全部 15 個特徵").click()
        assert details.locator(".radar-feature-item").count()==15
        assert details.locator(".radar-feature-minor").count()==3
        details.get_by_label("只看有影響的").check()
        assert details.locator(".radar-feature-item").count()==12 and details.locator(".radar-feature-minor").count()==0
        details.get_by_label("只看有影響的").uncheck()
        assert details.locator(".radar-feature-item").count()==15
        details.get_by_role("button",name="收合至前 12 個特徵").click()
        assert details.locator(".radar-feature-item").count()==12
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        page.get_by_text("詳細資料",exact=True).click()
        assert page.get_by_text("排名位置：33.1 / 100").is_visible()
        page.get_by_text("資料來源與擷取紀錄",exact=True).click()
        page.get_by_text("顯示最近 2 筆，共 427 筆",exact=True).click()
        assert page.get_by_text("測試公告",exact=True).is_visible()
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        page.select_option("#ft-radar-mode","historical_backtest")
        page.wait_for_function("document.querySelector('.radar-level')?.textContent==='需留意'")
        assert page.locator(".radar-level").all_text_contents()==["需留意","高度留意"]
        details=page.locator(".radar-feature-details")
        details.locator(":scope > summary").click()
        details.locator("select").select_option("content")
        assert details.locator('[data-feature="bd_w90_n_amounts"] .radar-feature-minor').count()==1
        details.get_by_label("只看有影響的").check()
        assert details.locator(".radar-feature-item").count()==0
        details.get_by_label("只看有影響的").uncheck()
        details.locator("select").select_option("headline")
        assert details.locator(".radar-feature-minor").count()==0
        page.select_option("#ft-radar-mode","prospective")
        page.wait_for_function("document.querySelector('.radar-level')?.textContent==='未見明顯異常訊號'")
        page.goto(base+"/financial-risk-forecast.html?ticker=9006")
        page.locator(".radar-level").first.wait_for()
        assert page.locator(".radar-feature-details").count()==0
        page.goto(base+"/financial-risk-forecast.html?ticker=9007")
        page.locator(".radar-level").first.wait_for()
        details=page.locator(".radar-feature-details")
        details.locator(":scope > summary").click()
        assert details.locator(".radar-feature-raises").count()==1 and details.locator(".radar-feature-lowers").count()==1
        print("PASS relative thresholds, top 12, all, nulls, unknown names, independent model maximum, near-zero and old exports")
        for ticker in ("9008","9010"):
            page.goto(base+"/financial-risk-forecast.html?ticker="+ticker)
            page.locator(".radar-level").first.wait_for()
            assert page.locator(".radar-semantic").count()==0
        page.goto(base+"/financial-risk-forecast.html?ticker=9009")
        page.locator(".radar-level").first.wait_for()
        semantic=page.locator(".radar-semantic")
        semantic.locator("summary").click()
        assert semantic.locator(".radar-semantic-empty").count()==1
        assert semantic.locator(".radar-semantic-toggle").count()==0
        assert semantic.locator(".radar-semantic-row").count()==8
        details=page.locator(".radar-feature-details")
        details.locator(":scope > summary").click()
        assert details.locator('[data-feature="missing_feature"]').count()==0
        details.locator(".radar-feature-missing summary").click()
        assert details.locator(".radar-feature-missing-list").inner_text()=="missing_feature —"
        page.get_by_text("資料來源與擷取紀錄",exact=True).click()
        page.get_by_text("顯示最近 2 筆，共 427 筆",exact=True).click()
        assert page.locator(".radar-source-year a").count()==1
        assert page.locator(".radar-source-list .radar-source").count()==2
        print("PASS missing/null semantic, all zero, hidden empty features, yearly links")
        for ticker,word in [("9002","資料尚未符合分析條件"),("9003","此公司曾納入模型訓練"),("9004","這家公司尚無未來季度預警資料")]:
            page.goto(base+"/financial-risk-forecast.html?ticker="+ticker)
            page.get_by_text(word,exact=False).first.wait_for()
            assert page.locator(".radar-level").count()==0
        from pathlib import Path
        out=Path("forecast-ui-screenshots");out.mkdir(exist_ok=True)
        page.goto(base+"/financial-risk-forecast.html?ticker=9005")
        page.locator("#ft-processing-dialog").wait_for(state="visible")
        page.get_by_text("正在取得公開資訊觀測站公告…",exact=True).wait_for()
        page.screenshot(path=str(out/"offline-progress.png"))
        page.get_by_text("正在計算預警指標…",exact=True).wait_for()
        page.get_by_text("正在整理結果…",exact=True).wait_for()
        page.locator(".radar-level").wait_for()
        assert page.locator(".radar-level").inner_text()=="未見明顯異常訊號"
        assert page.locator("#ft-processing-dialog").is_hidden()
        page.screenshot(path=str(out/"offline-result.png"),full_page=True)
        page.goto(base+"/financial-risk-forecast.html?ticker=9005")
        page.locator("#ft-processing-dialog").wait_for(state="visible")
        page.locator(".ft-progress-close").click()
        page.get_by_role("button",name="確認取消").click()
        page.get_by_text("已取消本次查詢",exact=True).wait_for()
        page.wait_for_timeout(250)
        assert polls["cancelled"] and page.locator(".radar-level").count()==0
        assert not errors,errors
        print("PASS future default, exact 33.1, evidence published_at, null content, mobile, historical switch, ineligible, training, 404")
        browser.close()
if __name__=="__main__":
    try:main()
    finally:server.shutdown()
