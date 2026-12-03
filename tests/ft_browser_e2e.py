"""Real Chromium E2E against disposable Flask/FastAPI containers.

No production accounts, Firestore, or external news submissions.
The numerical claim test uses an explicitly synthetic fixture in isolated SQLite.
"""
import io
import json
import os
import re
import uuid
from pathlib import Path

from playwright.sync_api import sync_playwright, expect
import fitz
from openpyxl import Workbook
from docx import Document
from PIL import Image, ImageDraw, ImageFont

WEB = "http://127.0.0.1:18080"
API = "http://127.0.0.1:18081"
ROOT = Path(__file__).resolve().parents[1]
FIXTURE = "FinTrust browser validation 2025"
def passed(label):
    print("PASS browser: " + label, flush=True)

def attach(page, name, mime, data, expected, timeout=60000):
    page.locator("#ft-query").fill("")
    page.locator("#ft-attach").set_input_files({"name":name,"mimeType":mime,"buffer":data})
    expect(page.locator("#ft-query")).to_have_value(re.compile(re.escape(expected), re.I), timeout=timeout)
    expect(page.locator("#ft-processing-dialog")).to_have_count(1)
    expect(page.locator("#ft-processing-dialog")).to_be_hidden()
    passed("file extraction " + name)

with sync_playwright() as pw:
    browser = pw.chromium.launch(headless=True)
    ctx = browser.new_context(accept_downloads=True)
    page = ctx.new_page()
    page.set_default_timeout(25000)
    errors = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    # Existing visual regression checks must not contact MOPS or real news.
    # The release check tests the actual two-service job start/status/cancel contract.
    def isolated_live_job(route):
        route.fulfill(status=503, content_type="application/json",body='{"success":false}')
    page.route("**/api/financial/live-query/jobs", isolated_live_job)
    page.goto(WEB + "/")
    expect(page.locator("#ft-home-query")).to_be_visible()
    expect(page.locator("#ft-top-nav a")).to_have_count(4)
    expect(page.locator('#ft-top-nav a[href="risk-workbench.html"]')).to_have_count(0)
    assert "gradient" in page.locator("body").evaluate("(el)=>getComputedStyle(el).backgroundImage")
    assert page.locator(".ft-chat").evaluate("(el)=>getComputedStyle(el).backgroundColor") == "rgba(255, 255, 255, 0.82)"
    page.locator("#ft-home-query").fill("2330")
    page.locator("#ft-home-submit").click()
    expect(page).to_have_url(re.compile(r"financial-audit\.html\?ticker=2330"))
    expect(page.locator(".ft-snapshot-message")).to_be_visible()
    passed("homepage navigation and no invented snapshot for 2330")

    page.goto(WEB + "/financial-audit.html?ticker=6505")
    expect(page.locator(".ft-sheet-summary")).to_be_visible()
    expect(page.locator("#ft-processing-dialog")).to_be_hidden(timeout=35000)
    expect(page.locator("#ft-fin-risk-dashboard")).to_be_visible()
    expect(page.locator(".ft-fin-risk-overall")).to_contain_text("單模型警示")
    expect(page.locator(".ft-fin-risk-overall strong")).to_have_text("1 / 2")
    expect(page.locator(".ft-fin-risk-trend")).to_have_count(2)
    expect(page.locator(".ft-fin-dial-value")).to_have_text(re.compile(r"\d+\.\d / 100"))
    expect(page.locator(".ft-fin-dial svg")).to_be_visible()
    expect(page.locator(".ft-fin-contribution")).to_have_count(15)
    page.locator(".ft-fin-contribution").first.click()
    expect(page.locator("#ft-formula-details")).to_be_visible()
    page.get_by_role("button",name="財務報表",exact=True).click()
    expect(page.locator("#ft-sheet-body .ft-sheet-table")).to_have_count(3)
    passed("actual dual-model risk dashboard, signed contribution drill-down and original statements retained")
    snapshot = json.loads((ROOT/"ft-mops-data.json").read_text(encoding="utf-8"))
    company = next(group["6505"] for group in snapshot["industries"].values() if "6505" in group)
    for year in sorted(company["years"]):
        page.locator("#ft-year").select_option(year)
        for index, (model, key) in enumerate((("beneish","M_score"),("dechow","F_score"))):
            expected = company["years"][year][model].get(key)
            value = page.locator(".ft-sheet-stat strong").nth(index)
            expect(value).to_have_text("—" if expected is None else f"{expected:,.4f}")
    page.locator("#ft-year").select_option("2021")
    expect(page.locator(".ft-fin-risk-overall")).to_contain_text("資料不足")
    expect(page.locator(".ft-fin-risk-overall strong")).to_have_text("0 / 1" if not company["years"]["2021"]["beneish"]["flag"] else "1 / 1")
    page.get_by_role("button", name="Beneish", exact=True).click()
    expect(page.locator(".ft-sheet-selectable")).to_have_count(8)
    page.locator(".ft-sheet-selectable").first.click()
    expect(page.locator("#ft-formula-details")).to_be_visible()
    page.get_by_role("button", name="Dechow", exact=True).click()
    expect(page.locator(".ft-sheet-selectable")).to_have_count(7)
    with page.expect_download() as download:
        page.get_by_role("button", name="下載目前表格 CSV").click()
    assert download.value.suggested_filename.endswith("_dechow.csv")
    page.get_by_role("button", name="官方來源", exact=True).click()
    expect(page.locator("#ft-sheet-body")).to_contain_text("原始檔名")
    passed("five-year snapshot scores, 8+7 formulas, CSV download and source panel")
    response=ctx.request.get(WEB+"/api/research/annual-model-results/6505/2025")
    assert response.ok and response.json()["data"]["record"]["beneish"]["M_score"]==company["years"]["2025"]["beneish"]["M_score"]
    assert ctx.request.get(WEB+"/api/research/annual-model-results/2330/2025").status==404
    passed("archived annual financial model backend output matches source snapshot")

    # Renderer-only JSD fixture: does not assert live official archive completeness.
    page.evaluate("""() => FTNarrative.renderFromCard(document.querySelector('#ft-narrative-health'),
      {company_name:'CI fixture', narrative_shift:{period_1:'2025Q1',period_2:'2025Q2',
      metrics:{relevant_text_word_jsd:0.123456,topic_distribution_jsd:0.045678},data_quality:{passed:true}}},'6505')""")
    expect(page.locator("#ft-narrative-health")).to_contain_text("0.123456")
    expect(page.locator("#ft-narrative-health")).to_contain_text("通過文字品質檢查")
    page.route("**/api/financial/companies/2330/**", lambda route: route.fulfill(status=503,content_type="application/json",body='{"success":false}'))
    page.locator("#ft-company-search").fill("2330")
    page.locator("#ft-company-suggestions [role=option]").first.click()
    expect(page.locator(".ft-snapshot-message")).to_be_visible()
    expect(page.locator("#ft-narrative-health")).to_contain_text("目前無法取得這家公司的文字比較結果")
    expect(page.locator("#ft-narrative-health")).not_to_contain_text("0.123456")
    page.unroute("**/api/financial/companies/2330/**")
    passed("JSD display and no stale previous-company values after a failed request")
    # Isolate UI layout and request routing using explicitly synthetic job data.
    # This is not a claim that MOPS was contacted or the financial model was executed.
    page.unroute("**/api/financial/live-query/jobs", isolated_live_job)
    seen_live = []
    job_id = "a"*48
    def live_create(route):
        body=route.request.post_data_json
        seen_live.append(body)
        route.fulfill(json={"success":True,"data":{"id":job_id,"state":"ready","stage":"company","ticker":body["ticker"],"period":body["period"],"required_periods":[body["period"]],"index":0}})
    def live_advance(route):
        body=seen_live[-1]
        route.fulfill(json={"success":True,"data":{"id":job_id,"state":"complete","stage":"complete","ticker":body["ticker"],"period":body["period"],"report_type":body["report_type"],"company":{"name":"CI fixture"},"required_periods":[body["period"]],"periods":[],"financial":{"period_basis":"TTM","basis":"TTM","beneish":{"M_Score":-2.5},"dechow":{"F_Score":None},"eight_features":[]},"news":{"status":"ok","articles":[]}}})
    page.route("**/api/financial/live-query/jobs",live_create)
    page.route("**/api/financial/live-query/jobs/"+job_id+"/advance",live_advance)
    expect(page.locator("#ft-report-type")).to_have_value("annual")
    assert all(v.endswith("Q4") for v in page.locator("#ft-live-period-choice option").evaluate_all("(els)=>els.map(e=>e.value)"))
    page.locator("#ft-report-type").select_option("quarter")
    page.locator("#ft-live-period-choice").select_option("2025Q3")
    page.locator("#ft-company-search").fill("1806")
    page.locator("#ft-live-query-run").click()
    expect(page.locator("#ft-live-query-report")).to_contain_text("CI fixture（1806）")
    assert seen_live[-1]=={"ticker":"1806","period":"2025Q3","report_type":"quarter"}, seen_live
    expect(page.locator("#ft-live-query-report")).to_contain_text("資料不足")
    expect(page.locator("#ft-live-query-report")).to_contain_text("-2.5")
    expect(page.locator("#ft-dual-model-risk")).to_contain_text("無法分類")
    assert page.locator("#ft-dual-model-risk").evaluate("(el)=>el.getBoundingClientRect().top") < page.locator("#ft-current-financial-screening").evaluate("(el)=>el.getBoundingClientRect().top")
    expect(page.locator("#ft-processing-dialog")).to_be_hidden(timeout=35000)
    assert page.locator("#ft-live-query-report").evaluate("(el)=>el.getBoundingClientRect().top") < page.locator("#ft-archived-financial").evaluate("(el)=>el.getBoundingClientRect().top")
    expect(page.locator("[data-ft-api-health]")).to_have_count(0)
    expect(page.locator("body")).not_to_contain_text("已取得後端資料")
    page.locator("#ft-report-type").select_option("annual")
    page.locator("#ft-live-period-choice").select_option("2025Q4")
    page.locator("#ft-live-query-run").click()
    expect(page.locator("#ft-processing-dialog")).to_be_hidden(timeout=35000)
    assert seen_live[-1]=={"ticker":"1806","period":"2025Q4","report_type":"annual"}, seen_live
    expect(page.locator("#ft-dual-model-risk .ft-model-classification")).to_have_count(1)
    expect(page.locator("#ft-dual-model-risk")).to_contain_text("年報 Decision Tree")
    page.unroute("**/api/financial/live-query/jobs",live_create)
    page.unroute("**/api/financial/live-query/jobs/"+job_id+"/advance",live_advance)
    # Pending dialog with deliberately held synthetic worker response.
    pending_routes=[]
    cancelled_ids=[]
    def held_advance(route):
        pending_routes.append(route)
    def stop_job(route):
        cancelled_ids.append(job_id)
        route.fulfill(json={"success":True,"data":{"id":job_id,"state":"cancelled","stage":"cancelled"}})
    page.route("**/api/financial/live-query/jobs",live_create)
    page.route("**/api/financial/live-query/jobs/"+job_id+"/advance",held_advance)
    page.route("**/api/financial/live-query/jobs/"+job_id+"/cancel",stop_job)
    page.locator("#ft-live-query-run").click()
    expect(page.locator("#ft-processing-dialog")).to_be_visible()
    expect(page.locator(".ft-progress-stage")).to_contain_text("正在核對上市櫃公司資料")
    page.locator(".ft-progress-close").click()
    expect(page.get_by_text("風險評估中，確定要取消動作？")).to_be_visible()
    page.get_by_role("button",name="繼續評估").click()
    assert cancelled_ids==[]
    page.locator(".ft-progress-close").click()
    page.get_by_role("button",name="確認取消").click()
    expect(page.locator("#ft-processing-dialog")).to_be_hidden(timeout=30000)
    expect(page.locator("#ft-live-query-report")).to_contain_text("已取消本次分析")
    assert cancelled_ids==[job_id]
    for held in pending_routes:
        try: held.abort()
        except Exception: pass
    page.unroute("**/api/financial/live-query/jobs",live_create)
    page.unroute("**/api/financial/live-query/jobs/"+job_id+"/advance",held_advance)
    page.unroute("**/api/financial/live-query/jobs/"+job_id+"/cancel",stop_job)
    page.route("**/api/financial/live-query/jobs", isolated_live_job)
    passed("typed ticker/quarter routing, current-risk-first layout, incomplete score, pending and confirmed cancellation")

    page.locator("#ft-language-toggle").click()
    expect(page.locator("h1")).to_have_text("Company health")
    page.locator("#ft-language-toggle").click()
    expect(page.locator("h1")).to_have_text("企業健檢")
    page.set_viewport_size({"width":390,"height":844})
    page.locator("#ft-menu-toggle").click()
    expect(page.locator("#ft-menu-toggle")).to_have_attribute("aria-expanded","true")
    page.keyboard.press("Escape")
    expect(page.locator("#ft-menu-toggle")).to_have_attribute("aria-expanded","false")
    page.set_viewport_size({"width":1280,"height":800})
    passed("Chinese/English and mobile menu")

    page.goto(WEB + "/analysis.html")
    page.locator("#ft-ticker").fill("2330")
    page.locator("#ft-mode").select_option("claim")
    def claim(text, expected):
        page.locator("#ft-query").fill(text)
        with page.expect_response(lambda r: r.url.endswith("/api/financial/claims/verify") and r.request.method=="POST") as response:
            page.locator("#ft-run").click()
        payload = response.value.json()
        assert response.value.status == 200 and payload["data"]["verdict"] == expected, payload
        expect(page.locator("#ft-result")).to_be_visible()
        expect(page.locator("#ft-run")).to_be_enabled()
        expect(page.locator("#ft-result")).to_contain_text({"supported":"資料支持","conflicting":"資料不一致","insufficient_evidence":"證據不足"}[expected])
    claim("台積電 2025 年第三季毛利率為 59.5%", "insufficient_evidence")
    ingest = ctx.request.post(API+"/api/v1/financial/facts/ingest",headers={"X-Ingestion-Token":"ci-test-only-token"},data={"facts":[{
        "ticker":"2330","company_name":"CI fixture only","semiconductor_subindustry":"晶圓代工",
        "metric":"gross_margin","period":"2025Q3","value":59.5,"unit":"%",
        "statement_type":"income_statement","source_kind":"mops_xbrl","source_url":"https://example.invalid/ci-fixture",
        "statement_scope":"consolidated","is_demo":False
    }]})
    assert ingest.ok, ingest.text()
    claim("台積電 2025 年第三季毛利率為 59.5%", "supported")
    claim("台積電 2025 年第三季毛利率為 10%", "conflicting")
    expect(page.locator("#ft-processing-dialog")).to_have_count(1)
    expect(page.locator("#ft-processing-dialog")).to_be_hidden()
    passed("real processing dialog closes after claim verification and restores controls")
    expect(page.locator("#ft-news-claim")).to_be_visible()
    expect(page.locator("#ft-news-external")).not_to_have_attribute("open","")
    page.locator('#ft-section-links a[href="#ft-news-external"]').click()
    expect(page.locator("#ft-news-external")).to_have_attribute("open","")
    passed("actual browser-to-API claim insufficient/support/conflict with isolated synthetic fixture")
    page.locator("#ft-mode").select_option("text")
    page.locator("#ft-query").fill("CI test text")
    with page.expect_response(lambda r:r.url.endswith("/api/analyze")) as risk:
        page.locator("#ft-run").click()
    expect(page.locator("#ft-result")).to_contain_text(str(risk.value.json()["score"])+"/100")
    expect(page.locator("#ft-result")).to_contain_text("模型輸出與判斷依據")
    passed("actual news risk API score is visible in the result page")
    with page.expect_response(lambda r:r.url.endswith("/api/news/intelligence") and r.request.method=="POST") as news_signal:
        page.locator("#ft-query").fill("內線消息保證獲利，現在馬上買，立即匯款")
        page.locator("#ft-run").click()
    news_data=news_signal.value.json()
    assert news_signal.value.ok and news_data["summary"]["level"]=="高", news_data
    expect(page.locator("#ft-result")).to_contain_text("新聞內容與投資導向分析")
    expect(page.locator("#ft-result")).to_contain_text("投資誘導訊號")
    passed("news ML investment cues shown through real Flask endpoint")
    page.locator("#ft-ticker").fill("")
    page.locator("#ft-mode").select_option("integrated")
    with page.expect_response(lambda r:r.url.endswith("/api/news/intelligence")) as ticker_free:
        page.locator("#ft-run").click()
    assert ticker_free.value.ok
    expect(page.locator("#ft-result")).to_contain_text("新聞內容與投資導向分析")
    passed("news screening supports an input without a company ticker")
    homepage=ctx.new_page()
    homepage.goto(WEB+"/")
    homepage.locator("#ft-home-query").fill("網傳神秘內線消息指出股價即將大漲")
    homepage.locator("#ft-home-submit").click()
    expect(homepage).to_have_url(re.compile("analysis.html"))
    expect(homepage.locator("#ft-result")).to_contain_text("新聞內容與投資導向分析",timeout=30000)
    homepage.close()
    passed("homepage automatically starts company-free news classification")
    page.locator("#ft-ticker").fill("2330")
    page.locator("#ft-mode").select_option("claim")
    page.locator("#ft-query").fill("台積電財報敘述" * 800)
    page.locator("#ft-run").click()
    expect(page.locator("#ft-status")).to_contain_text("5,000")
    expect(page.locator("#ft-run")).to_be_enabled()
    passed("long document claim fails closed rather than silently verifying a truncated excerpt")

    attach(page,"claim.txt","text/plain",FIXTURE.encode(),FIXTURE)
    attach(page,"claim.csv","text/csv",b"metric,value\nRevenue,12345","Revenue,12345")
    attach(page,"claim.json","application/json",b'{"metric":"Revenue","value":12345}',"Revenue")
    if os.getenv("FINTRUST_TEST_CDN") == "1":
        pdf = fitz.open()
        pdf.new_page().insert_text((72,72),FIXTURE,fontsize=16)
        attach(page,"claim.pdf","application/pdf",pdf.tobytes(),FIXTURE)
        pdf.close()
        wb=Workbook(); wb.active.append([FIXTURE,12345]); out=io.BytesIO(); wb.save(out)
        attach(page,"claim.xlsx","application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",out.getvalue(),FIXTURE)
        doc=Document(); doc.add_paragraph(FIXTURE); out=io.BytesIO(); doc.save(out)
        attach(page,"claim.docx","application/vnd.openxmlformats-officedocument.wordprocessingml.document",out.getvalue(),FIXTURE)
        img=Image.new("RGB",(1100,220),"white")
        ImageDraw.Draw(img).text((35,50),"FINTRUST TEST 2025",fill="black",font=ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",70))
        out=io.BytesIO(); img.save(out,format="PNG")
        attach(page,"claim.png","image/png",out.getvalue(),"FINTRUST",timeout=180000)
    else:
        print("PENDING external PDF/XLSX/DOCX/OCR CDN parser tests",flush=True)

    page.goto(WEB+"/member.html")
    expect(page).to_have_url(re.compile("login.html"))
    assert page.locator("#ft-google-signin svg path").count()==4
    assert page.locator("#ft-auth-email").evaluate("(el)=>getComputedStyle(el).backgroundColor")=="rgb(255, 255, 255)"
    assert page.locator(".auth-card").evaluate("(el)=>getComputedStyle(el).backgroundColor")=="rgba(255, 255, 255, 0.82)"
    passed("shared gradient surfaces, opaque input fields and multicolor Google identity mark")
    page.goto(WEB+"/register.html")
    email="ci-"+uuid.uuid4().hex+"@example.invalid"
    password="ci-test-password-2026"
    page.locator("[name=display_name]").fill("CI Test")
    page.locator("[name=email]").fill(email)
    page.locator("[name=password]").fill(password)
    page.locator("#memberRegisterForm button[type=submit]").click()
    expect(page).to_have_url(re.compile("member.html"))
    expect(page.locator("#profileForm [name=display_name]")).to_have_value("CI Test")
    page.locator("#profileForm [name=display_name]").fill("CI Updated")
    page.locator("#profileForm button[type=submit]").click()
    expect(page.locator("#profileStatus")).to_have_text("已儲存")
    page.locator("#preferenceForm [name=digest_frequency]").select_option("weekly")
    page.locator("#preferenceForm button[type=submit]").click()
    expect(page.locator("#preferenceStatus")).to_contain_text("已儲存")
    expect(page.locator("#watchlistTicker option[value='2330']")).to_have_count(1)
    page.locator("#watchlistTicker").select_option("2330")
    page.locator("#watchlistForm button[type=submit]").click()
    expect(page.locator("#watchlistItems")).to_contain_text("2330")
    page.reload()
    expect(page.locator("#profileForm [name=display_name]")).to_have_value("CI Updated")
    expect(page.locator("#preferenceForm [name=digest_frequency]")).to_have_value("weekly")
    expect(page.locator("#watchlistItems")).to_contain_text("2330")
    page.locator("#watchlistItems [data-remove='2330']").click()
    expect(page.locator("#watchlistItems")).not_to_contain_text("2330")
    page.locator("[data-member-logout]").click()
    expect(page).to_have_url(re.compile("login.html"))
    assert ctx.request.get(WEB+"/api/member/me").status == 401
    page.locator("[name=email]").fill(email)
    page.locator("[name=password]").fill(password)
    page.locator("#memberLoginForm button[type=submit]").click()
    expect(page).to_have_url(re.compile("member.html"))
    expect(page.locator("#profileForm [name=display_name]")).to_have_value("CI Updated")
    passed("development-only account registration, login/logout, persistent profile, preferences and watchlist")
    # Product no longer exposes synthetic Model Lab or demo member pages.
    assert ctx.request.get(WEB+"/risk-workbench.html").status==404
    assert ctx.request.get(WEB+"/member-demo.html").status==404
    for endpoint in ("card","metrics*","material-events"):
        page.route("**/api/financial/companies/6505/"+endpoint,lambda route: route.fulfill(status=503,content_type="application/json",body='{"success":false}'))
    page.goto(WEB+"/financial-audit.html?ticker=6505&view=history")
    expect(page.locator("#ft-live-dashboard")).to_contain_text("台塑化（6505）",timeout=40000)
    expect(page.locator("#ft-live-dashboard")).to_contain_text("626,159,096")
    expect(page.locator("#ft-external-evidence")).not_to_have_attribute("open","")
    expect(page.locator("#ft-external-evidence")).to_contain_text("國票證券")
    expect(page.locator("#ft-external-evidence")).to_contain_text("9 月合併營業額")
    expect(page.locator("#ft-external-evidence")).to_contain_text("869.28")
    expect(page.locator("#ft-narrative-health")).to_contain_text("兩場法說會公告摘要比較")
    expect(page.locator("#ft-narrative-health")).to_contain_text("Cosine Similarity")
    expect(page.locator("body")).not_to_contain_text("介面示範")
    expect(page.locator("footer")).to_contain_text("Mind the GAAP")
    # Check actual sidebar, scroll position, disclosure opening and mobile layout.
    expect(page.locator("#ft-historical-risk .ft-risk-needle")).to_be_visible()
    assert page.locator("#ft-historical-risk .ft-risk-needle").evaluate("(el)=>getComputedStyle(el).animationName")=="ft-risk-sweep"
    expect(page.locator('#ft-section-links a[href="#ft-dual-model-risk"]')).to_be_visible()
    expect(page.locator('#ft-section-links a[href="#ft-historical-risk"]')).to_be_visible()
    assert page.locator(".ft-section-sidebar").evaluate("(el)=>getComputedStyle(el).position")=="sticky"
    assert page.locator("#ft-historical-risk").evaluate("(el)=>el.getBoundingClientRect().top") < page.locator("#ft-archived-financial").evaluate("(el)=>el.getBoundingClientRect().top")
    assert page.locator("#ft-external-evidence").evaluate("(el)=>el===document.querySelector('#ft-section-content').lastElementChild")
    page.locator('#ft-section-links a[href="#ft-external-evidence"]').click()
    expect(page.locator("#ft-external-evidence")).to_have_attribute("open","")
    expect(page.locator('#ft-section-links a[href="#ft-external-evidence"]')).to_have_attribute("aria-current","location")
    page.locator('#ft-section-links a[href="#ft-historical-features"]').click()
    expect(page.locator('#ft-section-links a[href="#ft-historical-features"]')).to_have_attribute("aria-current","location")
    page.evaluate("""() => {const e=document.querySelector('#ft-narrative-health'),m=document.querySelector('.ft-section-layout');const offset=parseFloat(getComputedStyle(m).getPropertyValue('--ft-section-offset'));window.scrollTo({top:e.getBoundingClientRect().top+window.scrollY-offset,behavior:'instant'});}""")
    expect(page.locator('#ft-section-links a[href="#ft-narrative-health"]')).to_have_attribute("aria-current","location",timeout=5000)
    page.set_viewport_size({"width":390,"height":844})
    expect(page.locator("#ft-section-links")).to_be_visible()
    assert page.locator("#ft-section-links").evaluate("(el)=>getComputedStyle(el).display")=="flex"
    page.set_viewport_size({"width":1280,"height":800})
    passed("source-backed 6505 evidence, sticky navigation, scroll tracking and mobile layout")
    assert not errors, errors
    browser.close()
    print("CORE BROWSER E2E PASSED",flush=True)
