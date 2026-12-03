import tempfile
import unittest
from pathlib import Path
from openpyxl import load_workbook

from live_query_export import build_workbook
from flask_data_repository import SqliteFlaskDataRepository


class LiveExportTest(unittest.TestCase):
    def test_workbook_numeric_values_and_literal_text(self):
        job={"state":"complete","ticker":"1806","period":"2025Q4","company":{"name":"CI fixture"},
             "financial":{"period_basis":"年度","eight_features":[{"dimension":"成長性","label":"營收","value":12.5,"unit":"%","formula":"=literal"}],
                          "beneish":{"M_Score":-2.633364},"dechow":{"F_Score":None}},
             "periods":[{"period":"2025Q4","status":"available","sha":"a"*64,"values":{"sales":100},"provenance":[{"field":"sales"}]}],
             "news":{"status":"ok","articles":[{"title":"=1+1","source":"fixture","model_result":{"label":"rumor_like","feature_evidence":[{"term":"詞","contribution":.25}]}}]},
             "disclosures":{"status":"ok","items":[{"title":"公告","date":"2025-12-01"}]},
             "conferences":{"status":"ok","items":[{"title":"法說會"}]}}
        wb=load_workbook(build_workbook(job))
        self.assertEqual(wb["財務指標"]["G2"].value,12.5)
        self.assertEqual(wb["財務指標"]["I2"].data_type,"s")
        self.assertEqual(wb["財經新聞"]["C2"].value,"=1+1")
        self.assertEqual(wb["財經新聞"]["C2"].data_type,"s")
        self.assertEqual(wb["Beneish Dechow"]["E2"].value,-2.633364)
        self.assertIsNone(wb["Beneish Dechow"]["E3"].value)
        self.assertEqual(wb["重大訊息"]["C2"].value,"公告")
        self.assertEqual(wb["法說會"]["C2"].value,"法說會")
        self.assertEqual(wb["新聞模型依據"]["C2"].value,.25)
        self.assertEqual(wb["原始財務科目"]["C2"].value,100)
        with self.assertRaises(ValueError):
            build_workbook({"state":"cancelled"})

    def test_member_history_isolation_and_upsert(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo=SqliteFlaskDataRepository(Path(tmp)/"db.sqlite")
            item={"id":"a"*48,"ticker":"1806","period":"2025Q4","saved_at":"2026-12-04T01:00:00","m_score":-2.6}
            repo.save_member_analysis("a",item)
            repo.save_member_analysis("a",item)
            self.assertEqual(repo.list_member_analyses("a"),[item])
            self.assertEqual(repo.list_member_analyses("b"),[])
            self.assertFalse(repo.delete_member_analysis("b",item["id"]))
            self.assertTrue(repo.delete_member_analysis("a",item["id"]))
            self.assertEqual(repo.list_member_analyses("a"),[])


if __name__=="__main__":
    unittest.main()
