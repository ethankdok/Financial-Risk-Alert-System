"""Flask proxy for the early-warning risk ranking: whitelisted parameters, ticker/quarter validation, FastAPI errors passed through."""
import json
import unittest

from flask import Flask

from fintrust_client import FinTrustClient
from research_routes import create_research_blueprint


class _Resp:
    def __init__(self, payload): self.payload = json.dumps(payload).encode()
    def read(self): return self.payload
    def __enter__(self): return self
    def __exit__(self, *a): return None


class RiskProxyTests(unittest.TestCase):
    def setUp(self):
        self.seen = []

        def opener(req, timeout):
            self.seen.append(req.full_url)
            return _Resp({"scores": []})
        app = Flask(__name__)
        app.register_blueprint(create_research_blueprint(FinTrustClient(base_url="http://api.test", opener=opener)))
        self.c = app.test_client()

    def test_ranking_forwards_only_whitelisted_params(self):
        r = self.c.get("/api/research/risk/ranking?industry=22&target_quarter=2020Q4&model=content&limit=5&evil=1")
        self.assertEqual(r.status_code, 200)
        self.assertIn("/api/v1/research/risk/ranking?", self.seen[0])
        self.assertNotIn("evil", self.seen[0])
        self.assertIn("industry=22", self.seen[0])

    def test_bad_inputs_never_reach_the_backend(self):
        for url in ("/api/research/risk/ranking?model=x", "/api/research/risk/ranking?target_quarter=2020", "/api/research/risk/companies/abc"):
            self.assertEqual(self.c.get(url).status_code, 400)
        self.assertEqual(self.seen, [])

    def test_company_and_card(self):
        self.assertEqual(self.c.get("/api/research/risk/companies/8084").status_code, 200)
        self.assertEqual(self.c.get("/api/research/risk/model-card").status_code, 200)
        self.assertTrue(self.seen[0].endswith("/api/v1/research/risk/companies/8084"))


if __name__ == "__main__":
    unittest.main()
