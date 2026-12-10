"""Responsive visual regression on real tracked frontend files.
With FINTRUST_LAYOUT_EXPORT_DIR, render the private exported scores locally;
otherwise use explicit synthetic API records. No production login or network.
"""
import json, os, re, sys, io, math
from PIL import Image
from pathlib import Path
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from threading import Thread
from playwright.sync_api import sync_playwright

ROOT=Path(__file__).resolve().parents[1]
OUT=Path(os.getenv("FINTRUST_LAYOUT_OUTPUT","alignment-output")).resolve()
OUT.mkdir(parents=True,exist_ok=True)
class Handler(SimpleHTTPRequestHandler):
    def __init__(self,*a,**kw):super().__init__(*a,directory=str(ROOT),**kw)
    def log_message(self,*args): pass

row={"ticker":"2330","target_quarter":"2027Q1","analysis_mode":"prospective","as_of":"2026-12-10","cutoff":"2026-12-10T05:41:38+08:00","generated_at":"2026-12-10T05:41:38+08:00","eligible":True,"preliminary":True,"seen_in_training":False,"n_events":427,"headline":{"index":33.1,"level":"low","drivers":[{"feature":"w365_topic_financing","push":.001,"value":9},{"feature":"w90_topic_related_party","push":.0007,"value":5},{"feature":"w90_risk_event_count","push":.0001,"value":5}]},"content":None,"evidence":[{"title":"公告董事會決議","published_at":"2026-11-26T15:51:56+08:00","source_url":"https://mops.twse.com.tw/"}]}

# Deliberately unsorted synthetic features. Maximum 0.0015, 10% threshold 0.00015.
def feature_fixture():
    keys=["w365_topic_financing","w90_n","bd_w30_n_amounts","unknown_model_signal","w30_n","w365_risk_event_count","w90_topic_legal","w30_topic_related_party","w90_topic_financing","w365_n","w30_topic_legal","risk_event_count","w90_topic_revenue","w365_topic_investment","w180_n"]
    boundary=.0015*.1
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
card={"validation":"leave-one-industry-out","models":{"headline":{"metrics":{"macro_roc_auc":.881,"auc_ci95":[.791,.963]}}}}
historical=[]
export=os.getenv("FINTRUST_LAYOUT_EXPORT_DIR")
if export:
    d=Path(export)
    row=next(x for x in json.loads((d/"forecast_scores.json").read_text())["scores"] if x["ticker"]=="2330" and x["target_quarter"]=="2027Q1")
    card=json.loads((d/"model_card.json").read_text())
    historical=json.loads((d/"risk_scores.json").read_text())["scores"]
companies=[{"ticker":"2330","name":"台積電","company_name":"台積電","industry":"半導體業"},{"ticker":"8084","name":"巨虹","company_name":"巨虹","industry":"電子通路業"}]
member={"id":"local-layout","display_name":"FinTrust","email":"layout@example.invalid","auth_provider":"local"}
server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
Thread(target=server.serve_forever,daemon=True).start()
base=f"http://127.0.0.1:{server.server_port}"
report={"source":"private exports" if export else "synthetic layout fixture","widths":{}}
def main():
    with sync_playwright() as p:
        launch={"headless":True,"args":["--no-sandbox"]}
        if os.getenv("FINTRUST_CHROMIUM"):launch["executable_path"]=os.environ["FINTRUST_CHROMIUM"]
        browser=p.chromium.launch(**launch)
        for width in [375,768,1280]:
            page=browser.new_page(viewport={"width":width,"height":900},reduced_motion="reduce",locale="zh-TW")
            errors=[];page.on("pageerror",lambda e:errors.append(str(e)))
            page.add_init_script("Date.now=()=>Date.parse('2026-12-10T06:00:00+08:00')")
            def route(r):
                u=r.request.url
                if not u.startswith(base):return r.abort()
                path=u[len(base):].split("?")[0]
                if path=="/api/research/risk/forecast/2330/jobs":return r.fulfill(json={"success":True,"data":{"status":"completed","record":row,"from_store":True}})
                if path=="/api/research/risk/forecast/2330":return r.fulfill(json={"success":True,"data":{"scores":[row]}})
                if path=="/api/research/risk/model-card":return r.fulfill(json={"success":True,"data":card})
                if path=="/api/research/risk/companies/8084":return r.fulfill(json={"success":True,"data":{"scores":[x for x in historical if x["ticker"]=="8084"]}})
                if path=="/api/member/me":return r.fulfill(json={"success":True,"member":member})
                if path=="/api/member/watchlist":return r.fulfill(json={"success":True,"items":[{"ticker":"2330","company_name":"台積電","alert_enabled":True}]})
                if path=="/api/member/notifications":return r.fulfill(json={"success":True,"items":[],"notifications":[]})
                if path.startswith("/api/member/"):return r.fulfill(json={"success":True,"items":[],"records":[],"data":{}})
                if path=="/api/financial/companies":return r.fulfill(json={"success":True,"data":{"companies":companies}})
                if path.startswith("/api/") or path.startswith("/data/"):return r.fulfill(status=503,json={"success":False})
                return r.continue_()
            page.route("**/*",route)
            def bounds(sel):return page.locator(sel).first.bounding_box()
            def no_overflow(label):
                result=page.evaluate("({viewport:innerWidth,scroll:document.documentElement.scrollWidth,body:document.body.scrollWidth})")
                assert result["scroll"]<=width+1,(label,width,result,page.evaluate("[...document.querySelectorAll('body *')].filter(e=>e.getBoundingClientRect().right>innerWidth+1&&getComputedStyle(e).position!=='absolute').slice(0,12).map(e=>[e.tagName,e.className,Math.round(e.getBoundingClientRect().right)])"))
                assert page.locator("#ft-top-nav a").count()==4,(label,"navigation")
                return result
            page.goto(base+"/financial-risk-forecast.html?ticker=2330")
            page.locator(".radar-level").first.wait_for()
            assert page.locator("h1").inner_text()=="未來財報不實風險分析"
            assert not page.locator(".radar-subtitle").count()
            assert page.locator(".radar-level").first.inner_text()=="未見明顯異常訊號"
            assert page.locator("#ft-processing-dialog").count()==0 or page.locator("#ft-processing-dialog").is_hidden()
            b1,b2=bounds("#ft-radar-company"),bounds("#ft-radar-form button[type=submit]")
            assert abs(b1["height"]-b2["height"])<=1,(width,b1,b2)
            if width>=768:assert abs(b1["y"]-b2["y"])<=1,(width,b1,b2)
            box=bounds("#ft-radar-form")
            padding=page.locator("#ft-radar-form").evaluate("(e)=>parseFloat(getComputedStyle(e).paddingLeft)")
            if width>=768:
                assert abs(b2["x"]-(b1["x"]+b1["width"])-padding)<=1,(width,"search gap")
                assert abs(box["x"]+box["width"]-b2["x"]-b2["width"]-padding-1)<=1,(width,"right padding")
            geom=page.locator("#ft-disclosure-radar>details").evaluate_all("(els)=>els.map(e=>{let r=e.getBoundingClientRect(),s=e.querySelector('summary'),cs=getComputedStyle(s);return {x:r.x,w:r.width,p:parseFloat(cs.paddingLeft),right:parseFloat(cs.paddingRight)}})")
            assert len(geom)==(3+bool(row["headline"].get("features"))+bool(row.get("semantic"))),(width,geom)
            assert all(abs(g["x"]-geom[0]["x"])<=1 and abs(g["w"]-geom[0]["w"])<=1 and g["p"]>=16 and abs(g["p"]-g["right"])<=1 for g in geom),(width,geom)
            tracks=page.locator(".radar-driver .radar-track").evaluate_all("(els)=>els.map(e=>e.getBoundingClientRect().x)")
            assert max(tracks)-min(tracks)<=1,(width,tracks)
            checks={"forecast":no_overflow("forecast"),"search":{"input":b1,"button":b2},"accordion":geom}
            def capture_section(selector, name, include_header=False):
                page.evaluate("window.scrollTo(0,0)")
                page.wait_for_timeout(100)
                rect=page.locator(selector).evaluate("(e)=>{const r=e.getBoundingClientRect();return {top:r.top+scrollY,bottom:r.bottom+scrollY}}")
                image=Image.open(io.BytesIO(page.screenshot(full_page=True,animations="disabled")))
                top=0 if include_header else max(0,math.floor(rect["top"])-12)
                image.crop((0,top,image.width,min(image.height,math.ceil(rect["bottom"])+16))).save(OUT/f"{width}-{name}.png")
            capture_section("#ft-radar-form","search",True)
            capture_section("#ft-disclosure-radar","result")
            details=page.locator(".radar-feature-details")
            if details.count():
                details.locator(":scope > summary").click()
                checks["feature_default"]=no_overflow("feature_default")
                assert details.locator(".radar-feature-item").count()==min(12,len(row["headline"]["features"]))
                capture_section(".radar-feature-details","features")
                button=details.locator(".radar-feature-toggle")
                if button.is_visible():button.click()
                checks["feature_all"]=no_overflow("feature_all")
                assert details.locator(".radar-feature-item").count()==len(row["headline"]["features"])
                geometry=details.locator(".radar-feature-item").evaluate_all("(rows)=>rows.map(r=>Array.from(r.children).map(c=>{const b=c.getBoundingClientRect();return {x:b.x,y:b.y,w:b.width,h:b.height}}))")
                if width>=768:
                    assert all(all(abs(r[i]['x']-geometry[0][i]['x'])<=1 and abs(r[i]['w']-geometry[0][i]['w'])<=1 for i in range(4)) for r in geometry),(width,geometry)
                    headers=details.locator(".radar-feature-head>div").evaluate_all("(els)=>els.map(e=>e.getBoundingClientRect().x)")
                    assert all(abs(headers[i]-geometry[0][i]['x'])<=1 for i in range(4))
                else:
                    assert all(r[0]['y']<r[1]['y'] and abs(r[1]['y']-r[2]['y'])<=1 and abs(r[1]['y']-r[3]['y'])<=1 for r in geometry),(width,geometry)
                bars=details.locator(".radar-feature-track").evaluate_all("(els)=>els.map(e=>e.getBoundingClientRect().x)")
                if bars:assert max(bars)-min(bars)<=1,(width,bars)
                checks["feature_columns"]=geometry[0]
                capture_section(".radar-feature-details","features-all")
                details.locator(":scope > summary").click()
            semantic=page.locator(".radar-semantic")
            if semantic.count():
                assert semantic.get_attribute("open") is None
                semantic.locator("summary").click()
                assert semantic.locator(".radar-semantic-row").count()==8
                assert semantic.locator(".radar-semantic-value").last.inner_text()=="—"
                button=semantic.locator(".radar-semantic-toggle").first
                button.focus();page.keyboard.press("Enter")
                assert button.get_attribute("aria-expanded")=="true"
                assert semantic.locator(".radar-semantic-match").count()==3
                link=semantic.locator(".radar-semantic-match a")
                assert link.count()==1 and link.get_attribute("href")=="https://mops.twse.com.tw/mops/web/t05st01"
                assert link.get_attribute("target")=="_blank" and link.get_attribute("rel")=="noopener noreferrer"
                assert semantic.locator(".radar-semantic-more").inner_text()=="另有 2 則"
                assert semantic.locator(".radar-semantic-match img").count()==0
                assert semantic.locator(".radar-semantic-mark").first.evaluate("(e)=>e.style.left")=="70%"
                assert semantic.locator(".radar-semantic-bar").first.evaluate("(e)=>e.style.width")=="84.4%"
                checks["semantic"]=no_overflow("semantic")
                capture_section(".radar-semantic","semantic")
                page.keyboard.press("Space");assert button.get_attribute("aria-expanded")=="false"
                semantic.locator("summary").click()
            for summary in page.locator("#ft-disclosure-radar>details>summary").all():summary.click()
            nested=page.locator("#ft-disclosure-radar details details>summary")
            if nested.count():nested.first.click()
            checks["expanded"]=no_overflow("expanded")
            capture_section("#ft-disclosure-radar","expanded")
            page.evaluate("()=>{window.layoutToken=FTProcessing.begin('正在分析公開重大訊息…',{cancelable:true});FTProcessing.update('正在取得公開資訊觀測站公告…',window.layoutToken)}")
            page.locator("#ft-processing-dialog").wait_for(state="visible")
            checks["dialog"]=no_overflow("dialog")
            page.screenshot(path=str(OUT/f"{width}-progress.png"))
            page.evaluate("()=>FTProcessing.finish(window.layoutToken)")
            for path,label,wait in [("/index.html","home","#ft-home-query"),("/financial-audit.html","audit","#ft-company-search"),("/member.html","member",".mw-toolbar"),("/member-settings.html","settings","#profileForm"),("/login.html","login","#memberLoginForm"),("/register.html","register","#memberRegisterForm")]:
                page.goto(base+path)
                page.locator(wait).first.wait_for()
                if label=="member":page.locator(".mw-card").first.wait_for()
                page.wait_for_timeout(250)
                checks[label]=no_overflow(label)
                page.screenshot(path=str(OUT/f"{width}-{label}.png"),full_page=True,animations="disabled")
            page.goto(base+"/financial-risk-forecast.html?ticker=2330")
            page.locator(".radar-level").first.wait_for()
            page.locator("#ft-language-toggle").click()
            page.wait_for_function("document.documentElement.lang==='en'")
            page.locator(".radar-level").first.wait_for()
            assert page.locator("h1").inner_text()=="Future Financial Statement Misstatement Risk Analysis"
            checks["forecast_en"]=no_overflow("forecast_en")
            if page.locator(".radar-feature-details").count():
                page.locator(".radar-feature-details>summary").click()
                assert page.locator(".radar-feature-head").all_text_contents()==["FeatureThis companyTypicalEffect"]
                assert page.get_by_text("Only meaningful effects",exact=True).count()==1
                checks["feature_en"]=no_overflow("feature_en")
            if page.locator(".radar-semantic").count():
                semantic=page.locator(".radar-semantic")
                semantic.locator("summary").click()
                assert semantic.locator("summary").inner_text()=="Semantic signals"
                assert semantic.locator(".radar-semantic-label").first.inner_text()=="Restated or corrected filings"
                assert semantic.get_by_text("No close disclosures",exact=True).count()==7
                checks["semantic_en"]=no_overflow("semantic_en")
            page.screenshot(path=str(OUT/f"{width}-forecast-en.png"),full_page=True,animations="disabled")
            assert not errors,errors
            checks["page_errors"]=errors
            report["widths"][str(width)]=checks
            (OUT/"report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2))
            print(f"PASS {width}px: forecast geometry, expanded details, progress, home, audit, member, settings, login, register",flush=True)
            page.close()
        browser.close()
if __name__=="__main__":
    try:main()
    finally:server.shutdown()
