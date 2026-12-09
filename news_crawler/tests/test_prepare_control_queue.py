import unittest
from news_crawler.prepare_192_crawl_queue import select

class TestControlQueue(unittest.TestCase):
    def test_outside_prediction_window_excluded(self):
        cohort=[{"ticker":"1817","alias":"凱撒衛","prediction_cutoff":"2020/6/30"}]
        candidates=[
            {"ticker":"1817","published_date":"2020-05-01","article_url":"https://example.com/a","article_title":"凱撒衛公司"},
            {"ticker":"1817","published_date":"2020-07-01","article_url":"https://example.com/b","article_title":"事後暴露新聞"},
            {"ticker":"1817","published_date":"2017-01-01","article_url":"https://example.com/c","article_title":"太早"},
        ]
        queue,coverage=select(cohort,candidates,[],max_each=5)
        self.assertEqual(len(queue),1)
        self.assertEqual(queue[0]["發布日期"],"2020/05/01")
        self.assertEqual(coverage[0]["selected_for_crawl"],1)

    def test_no_articles_does_not_imply_zero_risk(self):
        cohort=[{"ticker":"1810","alias":"和成","prediction_cutoff":"2020/6/30"}]
        queue,coverage=select(cohort,[],[],max_each=5)
        self.assertEqual(queue,[])
        self.assertEqual(coverage[0]["indexed_candidates"],0)
        self.assertIn("do not infer zero-news",coverage[0]["notes"])

if __name__=="__main__":
    unittest.main()
