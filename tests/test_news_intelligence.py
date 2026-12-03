"""Focused regression tests for news *language cues*, not fake-news truth labels."""
from __future__ import annotations
import csv
import hashlib
import os
import tempfile
import unittest
from pathlib import Path

from news_intelligence import SEED, MAX_TEXT, active_model, analyze_news, train_validated_csv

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

    def test_group_split_training_and_operator_sha_pin(self):
        # TEST DATA ONLY: generated sentences are not human-labelled real-world news.
        with tempfile.TemporaryDirectory() as tmp:
            path, artifact = Path(tmp) / "synthetic_ci.csv", Path(tmp) / "trusted_ci_model.pkl"
            cases = (
                ("本季公司公告營業收入與財務資訊，資料來源是公開資訊觀測站", 0, 0),
                ("投資群組帶單現在立刻買入保證獲利，趕快私訊進群", 1, 0),
                ("匿名高層偷偷透露公司尚未公告的重大交易消息", 0, 1),
                ("內線人士說股價要翻倍，趕緊入金跟單", 1, 1),
                ("官方法說會說明公司產品與營業利益率，沒有交易推薦", 0, 0),
                ("網路流出未經證實的圖片，匿名人士爆料企業改組", 0, 1),
            )
            with path.open("w", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(f, fieldnames=["document_id", "text", "investment_inducement", "unverified_claim_cues", "label_source"])
                w.writeheader()
                for group in range(48):
                    for ix, (sentence, inducement, rumor) in enumerate(cases):
                        w.writerow(dict(document_id=f"CI-fixture-{group:03d}", text=sentence+f" 資料識別 {group} 內容 {ix}",
                                        investment_inducement=inducement, unverified_claim_cues=rumor,
                                        label_source="human_verified"))
            result = train_validated_csv(path, artifact)
            self.assertTrue(artifact.exists())
            self.assertEqual(result["sha256"], hashlib.sha256(artifact.read_bytes()).hexdigest())
            self.assertGreaterEqual(result["metadata"]["test_count"], 40)
            self.assertEqual(result["metadata"]["training_source"], "human_verified")
            for metric in result["metadata"]["metrics"].values():
                self.assertIn("precision", metric)
                self.assertIn("recall", metric)
                self.assertIn("f1", metric)
            old_path, old_hash = os.getenv("FINTRUST_NEWS_MODEL_PATH"), os.getenv("FINTRUST_NEWS_MODEL_SHA256")
            try:
                os.environ["FINTRUST_NEWS_MODEL_PATH"] = str(artifact)
                os.environ["FINTRUST_NEWS_MODEL_SHA256"] = result["sha256"]
                active_model.cache_clear()
                loaded = analyze_news("匿名高層爆料股價即將上漲，現在加群跟單。")
                self.assertEqual(loaded["model"]["training_source"], "human_verified")
                os.environ["FINTRUST_NEWS_MODEL_SHA256"] = "0"*64
                active_model.cache_clear()
                with self.assertRaisesRegex(ValueError, "digest mismatch"):
                    analyze_news("測試新聞輸入")
            finally:
                if old_path is None: os.environ.pop("FINTRUST_NEWS_MODEL_PATH", None)
                else: os.environ["FINTRUST_NEWS_MODEL_PATH"] = old_path
                if old_hash is None: os.environ.pop("FINTRUST_NEWS_MODEL_SHA256", None)
                else: os.environ["FINTRUST_NEWS_MODEL_SHA256"] = old_hash
                active_model.cache_clear()

if __name__ == "__main__":
    unittest.main()
