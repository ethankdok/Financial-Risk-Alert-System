"""Visitor limits on the forecast job routes: counted only when a download really starts; stored results are free."""
import json
import unittest

from flask import Flask

import rate_limit
from fintrust_client import FinTrustClientError
from research_routes import create_research_blueprint


class FakeApi:
    def __init__(self, status="queued"): self.status, self.calls = status, []
    def request(self, method, path, params=None):
        self.calls.append((method, path))
        return dict(status=self.status, job_id="a" * 32)
    def research_get(self, path, params=None): return {}


def app_with(api, **env):
    import os
    os.environ.update({k: str(v) for k, v in env.items()})
    app = Flask(__name__); app.register_blueprint(create_research_blueprint(api)); return app.test_client()


class RateLimitTest(unittest.TestCase):
    def tearDown(self):
        import os
        for k in ("FINTRUST_JOB_LIMIT", "FINTRUST_FORECAST_REQ_LIMIT", "FINTRUST_TRUSTED_PROXY_HOPS"): os.environ.pop(k, None)

    def start(self, c, ip="1.1.1.1", ticker="2330"):
        return c.post(f"/api/research/risk/forecast/{ticker}/jobs?target_quarter=2027Q1", headers={"X-Forwarded-For": ip})

    def test_new_downloads_are_limited_per_visitor_and_report_retry_after(self):
        c = app_with(FakeApi("queued"), FINTRUST_JOB_LIMIT=2)
        self.assertEqual([self.start(c).status_code for _ in range(2)], [200, 200])
        r = self.start(c)
        self.assertEqual(r.status_code, 429); self.assertGreater(int(r.headers["Retry-After"]), 0)
        self.assertEqual(json.loads(r.data)["detail"], "查詢次數過多，請稍後再試")
        self.assertEqual(self.start(c, ip="2.2.2.2").status_code, 200)  # another visitor is not affected

    def test_stored_results_do_not_use_the_allowance(self):
        api = FakeApi("completed"); c = app_with(api, FINTRUST_JOB_LIMIT=1)
        self.assertEqual([self.start(c).status_code for _ in range(5)], [200] * 5)

    def test_rejected_request_never_reaches_the_api(self):
        api = FakeApi("queued"); c = app_with(api, FINTRUST_JOB_LIMIT=1)
        self.start(c); n = len(api.calls); self.assertEqual(self.start(c).status_code, 429); self.assertEqual(len(api.calls), n)

    def test_polling_has_its_own_ceiling(self):
        c = app_with(FakeApi("running"), FINTRUST_FORECAST_REQ_LIMIT=3)
        codes = [c.get("/api/research/risk/forecast/jobs/" + "a" * 32, headers={"X-Forwarded-For": "3.3.3.3"}).status_code for _ in range(4)]
        self.assertEqual(codes, [200, 200, 200, 429])

    def test_only_the_entry_written_by_our_proxy_is_trusted(self):
        h = {"X-Forwarded-For": "6.6.6.6, 203.0.113.9"}  # first entry is whatever the visitor typed
        self.assertEqual(rate_limit.client_ip(h, "10.0.0.1", 1), "203.0.113.9")
        self.assertEqual(rate_limit.client_ip(h, "10.0.0.1", 2), "6.6.6.6")
        self.assertEqual(rate_limit.client_ip({}, "10.0.0.1", 1), "10.0.0.1")

    def test_window_forgets(self):
        t = [0.0]; w = rate_limit.SlidingWindow(1, 10, clock=lambda: t[0])
        w.hit("a"); self.assertGreater(w.retry_after("a"), 0); t[0] = 11; self.assertEqual(w.retry_after("a"), 0)


if __name__ == "__main__":
    unittest.main()
