"""Focused regression tests for news *language cues*, not fake-news truth labels."""
from __future__ import annotations
import csv
import tempfile
import unittest
from pathlib import Path

from news_intelligence import SEED, MAX_TEXT, analyze_news, train_validated_csv

class FinancialNewsModelTests(unittest.TestCase):
    def test_training_has_two_class_examples(self):
        self.assertGreaterEqual(len(SEED), 60)
        for index in (1, 2):
            self.assertEqual({x[index] for x in SEED}, {0, 1})

    def test_investment_inducement_cues(self):
        out = analyze_news("內部消息，保證獲利！現在馬上買，請立即匯款加入投資群。")
        self.assertEqual(out["summary"]["level"], "高")
        self.assertEqual(out["summary"]["investment_direction"], "買進導向")
        self.assertEqual(out["model"]["training_source"], "illustrative_bootstrap")
        cues = out["signals"][0]["matched_cues"]
        self.assertTrue(any(x["key"] == "guaranteed_return" for x in cues))
        self.assertTrue(all(x["excerpt"] in "內部消息，保證獲利！現在馬上買，請立即匯款加入投資群。" for x in cues))
        self.assertEqual(out["summary"]["truth_verdict"], "requires_official_evidence")

    def test_unverified_rumor_does_not_claim_false(self):
        out = analyze_news("匿名高層爆料公司明天宣布重大併購，消息還沒公開。")
        self.assertTrue(out["signals"][1]["matched_cues"])
        self.assertEqual(out["summary"]["truth_verdict"], "requires_official_evidence")
        self.assertNotIn("fake_news_probability", str(out))

    def test_official_filing_has_no_investment_prompt(self):
        out = analyze_news("台積電 2025 年第三季毛利率為 59.5%，依據官方財務報表。")
        self.assertTrue(out["summary"]["financial_claim_candidate"])
        self.assertEqual(out["summary"]["investment_direction"], "未觀察到明確交易指示")
        self.assertFalse(out["signals"][0]["matched_cues"])

    def test_caution_text_avoids_promoting_a_warning_as_an_inducement(self):
        out = analyze_news("警方提醒不要相信保證獲利的投資群組，小心立即匯款的詐騙話術。")
        self.assertFalse(out["signals"][0]["matched_cues"])

    def test_input_validation(self):
        for text in ("", " ", "x" * (MAX_TEXT + 1), 7):
            with self.subTest(text=str(text)[:16]):
                with self.assertRaises(ValueError):
                    analyze_news(text)

    def test_trainer_requires_human_labels(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "annotations.csv"
            with path.open("w", encoding="utf-8", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=["document_id", "text", "investment_inducement", "unverified_claim_cues", "label_source"])
                writer.writeheader()
                writer.writerow({"document_id": "one", "text": "保證獲利快進場", "investment_inducement": "1", "unverified_claim_cues": "0", "label_source": "auto_inferred"})
            with self.assertRaisesRegex(ValueError, "human_verified"):
                train_validated_csv(path, Path(tmp) / "model.pkl")

if __name__ == "__main__":
    unittest.main()
