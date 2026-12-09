import csv
import tempfile
import unittest
from pathlib import Path

from news_crawler.crawl_news import index_page, load_manifest, clean_public_article_text


class TestCrawlerManifest(unittest.TestCase):
    def test_search_page(self):
        self.assertTrue(index_page("https://www.moneydj.com/KMDJ/search/list.aspx?x=1"))
        self.assertFalse(index_page("https://www.1458.com.tw/newsD106663.html"))

    def test_moneydj_site_wrapper_is_not_part_of_article(self):
        raw = "| | | 新聞搜尋 呈現筆數：  其它欄位 " + "公開資訊觀測站重大訊息公告 公司營運資訊。\\n推薦新聞 |"
        cleaned = clean_public_article_text(raw, "https://www.moneydj.com/KMDJ/news/newsviewer.aspx?a=abc")
        self.assertTrue(cleaned.startswith("公開資訊觀測站重大訊息公告"))
        self.assertNotIn("新聞搜尋", cleaned)
        self.assertNotIn("推薦新聞", cleaned)

    def test_moneydj_fallback_title_trimming(self):
        title = "凱撒衛更正財報"
        raw = "| | | 新聞搜尋 呈現筆數：  日期區間： " + title + " 本文是公司公告的正確內容 推薦新聞 |"
        clean = clean_public_article_text(raw,"https://www.moneydj.com/KMDJ/news/newsviewer.aspx?a=def",title)
        self.assertTrue(clean.startswith(title))
        self.assertNotIn("新聞搜尋",clean)
        self.assertNotIn("推薦新聞",clean)

    def test_do_not_touch_other_publishers(self):
        raw = "一些原文新聞搜尋和推薦新聞，這是報導的一部分"
        self.assertEqual(clean_public_article_text(raw, "https://www.cna.com.tw/news/afe/123.aspx"),raw)

    def test_read_csv(self):
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp) / "sample.csv"
            with p.open("w", encoding="utf-8-sig", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["公司", "公司代碼", "發布日期", "事件季度", "標題", "文件摘要", "原始新聞網址（可爬蟲）"])
                writer.writerow(["巨虹", "8084", "2021/08/13", "2021Q3", "更正意見", "核閱更正", "https://example.com/a"])
            rows = load_manifest(p)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["company_code"], "8084")


if __name__ == "__main__":
    unittest.main()
