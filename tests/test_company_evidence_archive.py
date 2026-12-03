import unittest
from unittest.mock import patch
from company_evidence_archive import historical_card, enrich_job
from text_comparison import compare_texts


class HistoricalEvidenceTest(unittest.TestCase):
    def test_real_6505_values(self):
        card=historical_card("6505")
        self.assertEqual(card["company_name"],"台塑化")
        revenue=next(r for r in card["key_metrics"] if r["code"]=="revenue")
        self.assertEqual(revenue["period_values"]["2025FY"],626159096)
        score=next(r for r in card["annual_scores"] if r["period"]=="2025Q4")
        self.assertAlmostEqual(score["m_score"],-3.160938)
        self.assertAlmostEqual(score["f_score"],1.080702)
        self.assertTrue(all(r.get("text") and r.get("source_url") for r in card["material_events"]))
        self.assertTrue(all(r.get("text") and r.get("source_url") for r in card["investor_conferences"]))
        pair=card["announcement_comparison"]
        self.assertEqual(pair["periods"],["2026-09-16","2026-11-30"])
        self.assertEqual(pair["jsd"],compare_texts(*pair["texts"])["jsd"])

    def test_preserve_live_period_and_results(self):
        job={"state":"complete","ticker":"6505","period":"2026Q3",
             "financial":{"beneish":{"M_Score":None}},
             "disclosures":{"items":[{"title":"live result"}]}}
        with patch("company_evidence_archive.archived_news",return_value=[]):
            result=enrich_job(job)
        self.assertEqual(result["financial"],job["financial"])
        self.assertEqual(result["period"],"2026Q3")
        self.assertEqual(result["disclosures"],job["disclosures"])
        self.assertNotIn("historical_financial",job)
        self.assertTrue(result["conferences"]["archive_used"])
        self.assertEqual(result["historical_financial"]["scores"][-1]["period"],"2025Q4")

    def test_no_wrong_company_fallback(self):
        card=historical_card("999999")
        self.assertEqual(card["annual_scores"],[])
        self.assertEqual(card["material_events"],[])
        self.assertEqual(card["investor_conferences"],[])
        self.assertIsNone(card["company_name"])

    def test_pairwise_values(self):
        same=compare_texts("台塑化營業收入","台塑化營業收入")
        self.assertEqual(same["jsd"],0)
        self.assertEqual(same["cosine"],1)
        other=compare_texts("alpha beta","gamma delta")
        self.assertEqual(other["jsd"],1)
        self.assertEqual(other["cosine"],0)


if __name__=="__main__":
    unittest.main()
