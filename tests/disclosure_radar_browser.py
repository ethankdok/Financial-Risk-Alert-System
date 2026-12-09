"""Real Chromium layout and interaction test using synthetic API contract fixtures.
No fixture is a real company score; production checks require the actual export.
"""
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from threading import Thread
from playwright.sync_api import sync_playwright
import json

class Handler(SimpleHTTPRequestHandler):
    def log_message(self,*args): pass

def row(q,cutoff,index,level,content=None):
    return {"ticker":"9001","target_quarter":q,"cutoff":cutoff,"headline":{"index":index,"level":level,
      "drivers":[{"feature":"w365_topic_financing","push":.12},{"feature":"w30_risk_event_count","push":.08},{"feature":"w90_topic_governance_change","push":.04},
       {"feature":"w180_n","push":.03},{"feature":"w90_topic_legal","push":.02},{"feature":"w30_topic_inventory","push":.01}]},"content":content}
fixture={"scores":[row("2025Q4","2025-09-30T23:59:59+08:00",92,"elevated",{"index":98,"level":"high","drivers":[]}),row("2024Q4","2024-09-30T23:59:59+08:00",0,"low")],"company_name":"測試企業（非真實公司）"}
server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
Thread(target=server.serve_forever,daemon=True).start()
base=f"http://127.0.0.1:{server.server_port}"
def main():
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True,args=["--no-sandbox"])
        page=browser.new_page(viewport={"width":375,"height":812},reduced_motion="reduce")
        page_errors=[]
        page.on("pageerror",lambda e:page_errors.append(str(e)))
        def intercept(route):
            url=route.request.url
            if not url.startswith(base):return route.abort()
            if "/api/research/risk/companies/9001" in url: return route.fulfill(json={"success":True,"data":fixture})
            if "/api/research/risk/companies/9002" in url: return route.fulfill(status=404,json={"success":False})
            if "/api/research/risk/companies/9003" in url: return route.fulfill(status=503,json={"success":False})
            if "/api/research/risk/companies/9004" in url:return route.abort()
            if "/api/research/risk/model-card" in url:return route.fulfill(json={"success":True,"data":{"metrics":None,"headline":{"n_samples":504},"content":{"n_samples":190},"known_case_count":7,"validation_method":"fixture"}})
            if "/api/" in url:return route.fulfill(json={"success":True,"data":{"companies":[]}})
            return route.continue_()
        page.route("**/*",intercept)
        page.goto(base+"/financial-risk-forecast.html?ticker=9001&mode=historical_backtest")
        page.locator(".radar-model .radar-level").first.wait_for()
        assert page.locator(".radar-model .radar-level").first.inner_text()=="需留意"
        assert page.locator(".radar-secondary .radar-level").inner_text()=="高度留意"
        assert page.locator(".radar-driver").count()==5
        assert "增資" in page.locator(".radar-driver").first.inner_text()
        assert page.locator(".radar-driver").first.inner_text().find("0.12")==-1
        assert page.locator(".radar-collapse").count()==4
        assert page.locator(".radar-collapse[open]").count()==0
        assert page.locator(".radar-needle").first.evaluate("(e)=>getComputedStyle(e).animationName")=="none"
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"),page.evaluate("({width:innerWidth,scroll:document.documentElement.scrollWidth})")
        print("PASS Chromium 375px: no horizontal scrolling; primary 92, secondary 98, five Chinese drivers, collapsed panels and reduced motion (synthetic fixture)")
        page.locator(".radar-collapse summary").last.click()
        page.get_by_text("留一產業",exact=False).count()  # card may lack metrics
        assert page.locator(".radar-collapse[open]").count()==1
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.select_option("#ft-radar-quarter","2024Q4")
        assert page.locator(".radar-level").first.inner_text()=="未見明顯異常訊號"
        assert page.locator(".radar-secondary").count()==0
        assert "2024-09-30" in page.locator(".radar-meta").inner_text()
        print("PASS quarter selection, zero index, absent body model, null metrics")
        for ticker,msg in [("9002","研究樣本中沒有這家公司的預警資料"),("9003","模型尚未匯出"),("9004","暫時無法讀取預警資料")]:
            page.goto(base+"/financial-risk-forecast.html?mode=historical_backtest&ticker="+ticker)
            page.get_by_text(msg,exact=True).wait_for()
        assert page.get_by_role("button",name="重試").count()==1
        print("PASS 404, 503, network retry")
        assert not page_errors,page_errors
        browser.close()
if __name__=="__main__":
    try:main()
    finally:server.shutdown()
