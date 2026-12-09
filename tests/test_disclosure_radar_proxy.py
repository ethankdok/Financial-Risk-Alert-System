import json
import unittest
from flask import Flask
from research_routes import create_research_blueprint
from fintrust_client import FinTrustClientError

class Client:
    def __init__(self): self.calls=[]; self.ready=True
    def research_get(self,path,params=None):
        self.calls.append(path)
        if not self.ready: raise FinTrustClientError("missing",status_code=404,detail={"detail":"Not Found"})
        if path=="/risk/model-card":return {"metrics":None}
        if path=="/risk/companies/9001":return {"scores":[{"ticker":"9001","target_quarter":"2025Q4","cutoff":"2025-09-30T23:59:59+08:00","headline":{"index":92,"level":"elevated","drivers":[]}}]}
        raise FinTrustClientError("missing",status_code=404,detail={"detail":"Not Found"})

class TestRadarProxy(unittest.TestCase):
    def setUp(self):
        self.upstream=Client();app=Flask(__name__);app.register_blueprint(create_research_blueprint(self.upstream));self.client=app.test_client()
    def test_passthrough(self):
        r=self.client.get("/api/research/risk/companies/9001")
        self.assertEqual(r.status_code,200);self.assertEqual(r.json["data"]["scores"][0]["headline"]["index"],92)
        self.assertEqual(self.client.get("/api/research/risk/model-card").json["data"]["metrics"],None)
        self.assertEqual(self.client.get("/api/research/risk/companies/9002").status_code,404)
    def test_not_exported(self):
        self.upstream.ready=False
        self.assertEqual(self.client.get("/api/research/risk/model-card").status_code,503)
        self.assertEqual(self.client.get("/api/research/risk/companies/9001").status_code,503)
    def test_bad_ticker(self):
        self.assertEqual(self.client.get("/api/research/risk/companies/abc").status_code,400)
        self.assertEqual(self.upstream.calls,[])
if __name__=="__main__":unittest.main()
