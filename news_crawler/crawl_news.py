#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""FinTrust public-news fulltext crawler (research CLI, not a web endpoint)."""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
import time
from collections import Counter
from pathlib import Path
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup
from pypdf import PdfReader
import trafilatura

COLUMNS = ("company", "company_code", "source_date", "source_quarter",
           "source_title", "source_summary", "url", "status", "http_status",
           "final_url", "extracted_title", "published_date_from_page",
           "date_conflict", "text_chars", "sha256", "text_file", "error")
REQUIRED = ("公司", "公司代碼", "發布日期", "事件季度", "標題", "文件摘要")
UA = "FinTrustAcademicResearch/1.0 (public-pages-only; no-login-or-paywall-bypass)"


def load_manifest(path: Path):
    if path.suffix.lower() == ".xlsx":
        from openpyxl import load_workbook
        book = load_workbook(path, read_only=True, data_only=True)
        if "120篇事件明細" not in book.sheetnames:
            raise ValueError("Excel 必須包含「120篇事件明細」工作表")
        rows = list(book["120篇事件明細"].values)
        book.close()
    else:
        with path.open(encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.reader(fh))
    if not rows:
        raise ValueError("來源沒有資料")
    header = [str(v or "").strip() for v in rows[0]]
    url_name = next((x for x in ("原始新聞網址（可爬蟲）", "來源網址") if x in header), None)
    missing = [x for x in REQUIRED if x not in header]
    if missing or not url_name:
        raise ValueError("欄位缺失：" + ", ".join(missing + ([] if url_name else ["原始新聞網址（可爬蟲）"])))
    result = []
    for raw in rows[1:]:
        values = {h: str(raw[i] or "").strip() if i < len(raw) else "" for i, h in enumerate(header)}
        if not values[url_name]:
            continue
        result.append(dict(company=values["公司"], company_code=values["公司代碼"],
                           source_date=values["發布日期"], source_quarter=values["事件季度"],
                           source_title=values["標題"], source_summary=values["文件摘要"],
                           url=values[url_name]))
    return result


def index_page(url: str) -> bool:
    path = urlparse(url).path.lower().rstrip("/")
    return any(s in path for s in ("/search/list.aspx", "/news-categories")) or path in ("/news",)


class PublicFetcher:
    def __init__(self, delay: float, timeout: float):
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": UA, "Accept-Language": "zh-TW,zh;q=0.9"})
        self.delay, self.timeout = max(1.0, delay), timeout
        self.last_request = {}
        self.robots = {}

    def permitted(self, url: str) -> bool:
        p = urlparse(url)
        if p.scheme not in ("https", "http") or not p.hostname:
            return False
        origin = f"{p.scheme}://{p.netloc}"
        if origin not in self.robots:
            try:
                response = self.session.get(origin + "/robots.txt", timeout=min(self.timeout, 10))
                if response.status_code == 404:
                    self.robots[origin] = None
                elif response.status_code == 200:
                    rp = RobotFileParser()
                    rp.parse(response.text.splitlines())
                    self.robots[origin] = rp
                else:
                    self.robots[origin] = "UNKNOWN"
            except requests.RequestException:
                self.robots[origin] = "UNKNOWN"
        rule = self.robots[origin]
        return rule is None or (isinstance(rule, RobotFileParser) and rule.can_fetch(UA, url))

    def fetch(self, url):
        host = urlparse(url).netloc
        wait = self.delay - (time.monotonic() - self.last_request.get(host, 0))
        if wait > 0:
            time.sleep(wait)
        try:
            return self.session.get(url, timeout=self.timeout, allow_redirects=True)
        finally:
            self.last_request[host] = time.monotonic()


def clean_public_article_text(text, final_url, title=""):
    """Trim obvious site navigation around MoneyDJ article/announcement bodies.

    Conservative markers only. If no article marker is detected, keep the
    original text and require a later manual quality check.
    """
    host = (urlparse(final_url).hostname or "").lower()
    if host not in ("moneydj.com", "www.moneydj.com"):
        return text
    start_markers = ("公開資訊觀測站重大訊息公告", "MoneyDJ新聞")
    starts = [text.find(marker) for marker in start_markers if text.find(marker) >= 0]
    if starts:
        start = min(starts)
        if start > 0 and start < 2500:
            text = text[start:].lstrip()
    # An article's H1 heading can be more reliable than the page-wide extractor.
    # Trim search navigation only when the exact heading occurs in the text.
    if "新聞搜尋" in text[:180] and title:
        pos = text.find(title.strip())
        if 0 < pos < 2500:
            text = text[pos:].lstrip()
    foot = text.rfind("推薦新聞")
    if foot > int(len(text) * 0.65):
        text = text[:foot].rstrip().rstrip("|").rstrip()
    return text

def extract(response):
    if "pdf" in response.headers.get("content-type", "").lower() or response.content.startswith(b"%PDF"):
        text = "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(response.content)).pages[:80])
        return text.strip(), "", ""
    soup = BeautifulSoup(response.text, "html.parser")
    heading = soup.find("h1")
    title = heading.get_text(" ", strip=True) if heading else ""
    meta = soup.find("meta", attrs={"property": "article:published_time"}) or soup.find("meta", attrs={"name": "date"})
    published = meta.get("content", "") if meta else ""
    text = trafilatura.extract(response.text, include_comments=False, include_tables=True,
                               favor_precision=True, output_format="txt") or ""
    if not text:
        node = soup.find("article") or soup.find("main")
        if node:
            for tag in node(["script", "style", "nav", "footer"]):
                tag.decompose()
            text = node.get_text("\n", strip=True)
    return re.sub(r"\n{3,}", "\n\n", text).strip(), title, published


def process(item, fetcher, outdir, min_chars):
    result = {**item, **dict(status="", http_status="", final_url="", extracted_title="",
                            published_date_from_page="", date_conflict="", text_chars=0,
                            sha256="", text_file="", error="")}
    url = item["url"]
    if not re.match(r"^https?://[^/]+", url):
        result["status"] = "INVALID_URL"
        return result
    if index_page(url):
        result["status"] = "INDEX_PAGE_MANUAL_MATCH"
        return result
    if not fetcher.permitted(url):
        result["status"] = "ROBOTS_DISALLOWED_OR_UNKNOWN"
        return result
    try:
        res = fetcher.fetch(url)
        result["http_status"], result["final_url"] = res.status_code, res.url
        if res.status_code in (401, 403, 429):
            result["status"] = "ACCESS_RESTRICTED"
            return result
        if res.status_code != 200:
            result["status"] = "HTTP_ERROR"
            return result
        if not fetcher.permitted(res.url):
            result["status"] = "REDIRECT_ROBOTS_DISALLOWED"
            return result
        body, title, published = extract(res)
        body = clean_public_article_text(body, res.url, title)
        if not published and (urlparse(res.url).hostname or "").endswith("moneydj.com"):
            # MoneyDJ's header sometimes carries a date while meta tags do not.
            header_date = re.search(r"MoneyDJ新聞\\s+(20\\d{2}-\\d{2}-\\d{2})", body[:180])
            if header_date:
                published = header_date.group(1)
        result["extracted_title"], result["published_date_from_page"] = title, published
        result["text_chars"] = len(body)
        m = re.search(r"\d{4}[-/]\d{2}[-/]\d{2}", published)
        if m and m.group().replace("-", "/") != item["source_date"].replace("-", "/"):
            result["date_conflict"] = "REVIEW"
        if len(body) < min_chars:
            result["status"] = "TOO_SHORT_REVIEW"
            return result
        digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
        result["sha256"] = digest
        name = f'{item["company_code"]}_{item["source_date"].replace("/", "-")}_{digest[:10]}.txt'
        article = outdir / "articles" / name
        article.parent.mkdir(parents=True, exist_ok=True)
        article.write_text(body, encoding="utf-8")
        result["text_file"] = str(article.relative_to(outdir))
        result["status"] = "TEXT_EXTRACTED_UNVERIFIED"
    except (requests.RequestException, ValueError, OSError) as exc:
        result["status"], result["error"] = "FETCH_OR_PARSE_ERROR", str(exc)[:300]
    return result


def save(records, output):
    output.mkdir(parents=True, exist_ok=True)
    with (output / "crawl_results.csv").open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=COLUMNS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(records)
    with (output / "crawl_results.jsonl").open("w", encoding="utf-8") as fh:
        for row in records:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def main():
    parser = argparse.ArgumentParser(description="FinTrust 八家公司120筆新聞全文爬蟲")
    parser.add_argument("--input", required=True, type=Path, help="Google 試算表下載的 Excel/CSV")
    parser.add_argument("--out", type=Path, default=Path("news_crawler/results_fulltext"))
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--delay", type=float, default=2.5)
    parser.add_argument("--timeout", type=float, default=20)
    parser.add_argument("--min-chars", type=int, default=120)
    args = parser.parse_args()
    data = load_manifest(args.input)
    if args.limit > 0:
        data = data[:args.limit]
    fetcher = PublicFetcher(args.delay, args.timeout)
    previous = {}
    old = args.out / "crawl_results.csv"
    if old.exists():
        with old.open(encoding="utf-8-sig", newline="") as fh:
            for r in csv.DictReader(fh):
                if r.get("status") == "TEXT_EXTRACTED_UNVERIFIED" and (args.out / r.get("text_file", "")).is_file():
                    previous[(r["company_code"], r["source_date"], r["url"])] = r
    records = []
    for i, item in enumerate(data, 1):
        key = (item["company_code"], item["source_date"], item["url"])
        record = previous.get(key) or process(item, fetcher, args.out, args.min_chars)
        records.append(record)
        save(records, args.out)
        print(f'{i}/{len(data)} {item["company_code"]} {record["status"]}', flush=True)
    print("狀態統計:", dict(Counter(r["status"] for r in records)))
    print("結果檔:", (args.out / "crawl_results.csv").resolve())
    print("抓取成功不代表日期及文章內容已經人工查證。")


if __name__ == "__main__":
    main()
