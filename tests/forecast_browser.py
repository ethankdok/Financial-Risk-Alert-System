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
historical={"ticker":"9001","target_quarter":"2021Q4","cutoff":"2021-09-30T23:59:59+08:00","headline":{"index":93.4,"level":"elevated","drivers":[]},"content":{"index":97.6,"level":"high","drivers":[]}}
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
        page.locator(".radar-model details summary").first.click()
        assert page.get_by_text("排名位置：33.1 / 100").is_visible()
        page.get_by_text("資料來源與擷取紀錄",exact=True).click()
        page.get_by_text("顯示最近 1 筆，共 427 筆",exact=True).click()
        assert page.get_by_text("測試公告",exact=True).is_visible()
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        page.select_option("#ft-radar-mode","historical_backtest")
        page.wait_for_function("document.querySelector('.radar-level')?.textContent==='需留意'")
        assert page.locator(".radar-level").all_text_contents()==["需留意","高度留意"]
        page.select_option("#ft-radar-mode","prospective")
        page.wait_for_function("document.querySelector('.radar-level')?.textContent==='未見明顯異常訊號'")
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
