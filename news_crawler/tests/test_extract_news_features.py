import csv
import tempfile
import unittest
from pathlib import Path
from sys import path as sys_path

sys_path.insert(0,str(Path(__file__).resolve().parents[1]))
from extract_news_features import analyze_text,score_rows,aggregate

class FeatureTests(unittest.TestCase):
    def test_financial_risk_lexicon(self):
        a=analyze_text("董事會公告虧損及訴訟。財報更正，未來可能調整。")
        self.assertLess(a["score"],0)
        self.assertIn("financial_revision",a["risks"])
        self.assertGreater(a["uncertainty"],0)
        self.assertGreater(a["legal"],0)

    def test_quarter_shift_and_missing(self):
        rows=[
          dict(company_code="8084",source_date="2021/03/10",source_quarter="2021Q1",source_title="a",url="a",status="TEXT_EXTRACTED_UNVERIFIED",used=1,exclusion_reason="",text_chars=300,sentiment_score=-1,negative=1,uncertainty_hits=4,legal_hits=2,official_status="unverified_source",risk_types="financial_stress"),
          dict(company_code="8084",source_date="2021/09/10",source_quarter="2021Q3",source_title="b",url="b",status="TEXT_EXTRACTED_UNVERIFIED",used=1,exclusion_reason="",text_chars=300,sentiment_score=1,negative=0,uncertainty_hits=1,legal_hits=0,official_status="unverified_source",risk_types=""),
        ]
        q=aggregate(rows)
        self.assertEqual([r["quarter"] for r in q],["2021Q1","2021Q2","2021Q3"])
        self.assertIsNone(q[1]["sentiment_mean"])
        self.assertIsNone(q[2]["sentiment_change"])
        self.assertIsNone(q[1]["risk_event_count"])

    def test_status_and_date_conflict_excluded(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            (root/"articles").mkdir()
            (root/"articles"/"ok.txt").write_text("虧損、違反規定。"*20,encoding="utf-8")
            f=root/"crawl_results.csv"
            with f.open("w",encoding="utf-8",newline="") as out:
                w=csv.DictWriter(out,fieldnames=["company_code","source_date","source_quarter","source_title","url","status","saved_text_file","published_date_conflict"])
                w.writeheader()
                w.writerow(dict(company_code="8084",source_date="2021/03/10",source_quarter="2021Q1",source_title="財報更正",url="https://example.org/1",status="TEXT_EXTRACTED_UNVERIFIED",saved_text_file="articles/ok.txt",published_date_conflict=""))
                w.writerow(dict(company_code="8084",source_date="2021/03/11",source_quarter="2021Q1",source_title="bad",url="https://example.org/2",status="TEXT_EXTRACTED_UNVERIFIED",saved_text_file="articles/ok.txt",published_date_conflict="YES_CHECK_MANUALLY"))
            records=score_rows(f,root)
            self.assertEqual([x["used"] for x in records],[1,0])
            self.assertEqual(records[1]["exclusion_reason"],"published_date_conflict")

if __name__=="__main__":
    unittest.main()
