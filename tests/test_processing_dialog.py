"""FTProcessing dialog: delayed reveal, wording, no silent cancellation of earlier requests."""
import pathlib
import pytest

playwright = pytest.importorskip("playwright.sync_api")
ROOT = pathlib.Path(__file__).resolve().parents[1]
HTML = "<!doctype html><html><head><meta charset='utf-8'></head><body class='ft-app'><script src='ft-processing.js'></script></body></html>"


@pytest.fixture()
def page(tmp_path):
    (tmp_path / "index.html").write_text(HTML, encoding="utf-8")
    (tmp_path / "ft-processing.js").write_text((ROOT / "ft-processing.js").read_text(encoding="utf-8"), encoding="utf-8")
    with playwright.sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except Exception as exc:  # browser not installed
            pytest.skip(f"chromium unavailable: {exc}")
        pg = browser.new_page()
        pg.goto((tmp_path / "index.html").as_uri())
        yield pg
        browser.close()


def test_fast_work_never_shows_dialog(page):
    page.evaluate("()=>{const t=FTProcessing.begin('x',{cancelable:true});setTimeout(()=>FTProcessing.finish(t),50)}")
    page.wait_for_timeout(450)
    assert page.locator("#ft-processing-dialog").is_hidden()


def test_slow_work_shows_then_hides(page):
    page.evaluate("()=>{window.t=FTProcessing.begin('載入中',{cancelable:true})}")
    page.wait_for_selector("#ft-processing-dialog", state="visible", timeout=1500)
    page.evaluate("()=>FTProcessing.update('第二階段',window.t)")
    assert page.locator(".ft-progress-stage").inner_text() == "第二階段"
    page.evaluate("()=>FTProcessing.finish(window.t)")
    assert page.locator("#ft-processing-dialog").is_hidden()


def test_cancel_question_wording_and_second_begin_keeps_first_alive(page):
    page.evaluate("()=>{window.t1=FTProcessing.begin('a',{cancelable:true});window.s1=FTProcessing.signal(window.t1);"
                  "window.t2=FTProcessing.begin('b',{cancelable:true})}")
    page.wait_for_selector("#ft-processing-dialog", state="visible", timeout=1500)
    assert page.evaluate("()=>window.s1.aborted") is False
    page.click(".ft-progress-close")
    assert page.get_by_text("確定要取消這次查詢？").is_visible()
