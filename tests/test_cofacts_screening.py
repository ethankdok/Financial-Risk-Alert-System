import math
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import cofacts_screening as c

class CofactsScreeningTests(unittest.TestCase):
    def tearDown(self):
        c.load_model.cache_clear()

    def test_normalization_and_truncation(self):
        self.assertEqual(c.normalize(" ＡＢ C https://example.com/x　投資 "), "abc投資")

    def test_weighted_margin(self):
        model = {"terms": {"股票": [2.0, 0.7], "票股": [1.0, -0.2]}, "intercept": 0.1}
        x = 2.0*(1.0+math.log(2))
        expected = 0.1+(x*0.7-0.2)/math.sqrt(x*x+1.0)
        self.assertAlmostEqual(c.score_text("股票股票", model), expected)
        self.assertIsNone(c.score_text("完全沒有詞", model))

    def test_explanation_matches_input_and_signed_contribution(self):
        model = {"terms": {"股票": [2.0, 0.7], "票股": [1.0, -0.2]}, "intercept": 0.1}
        score, evidence = c.score_with_evidence("股票股票", model)
        self.assertAlmostEqual(score, c.score_text("股票股票", model))
        self.assertAlmostEqual(sum(x["contribution"] for x in evidence), score - 0.1, places=7)
        self.assertEqual({x["direction"] for x in evidence}, {"rumor_like", "non_rumor_like"})
        for x in evidence:
            self.assertIn(x["term"], x["normalized_excerpt"])
            self.assertIn(x["term"], "股票股票")

    def test_missing_model_is_not_negative(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ", {"FINTRUST_COFACTS_MODEL_PATH": str(Path(tmp)/"absent.gz")}):
            c.load_model.cache_clear()
            self.assertEqual(c.screen("保證獲利，現在馬上買進股票"), {"status": "unavailable"})

    def test_wrong_digest_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/"bad.gz"
            p.write_bytes(b"bad")
            with patch.dict("os.environ", {"FINTRUST_COFACTS_MODEL_PATH": str(p)}):
                c.load_model.cache_clear()
                with self.assertRaises(ValueError):
                    c.load_model()

if __name__ == "__main__":
    unittest.main()
