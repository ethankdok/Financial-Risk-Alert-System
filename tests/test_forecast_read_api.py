"""Read-only contract regression. Fixture values are not company predictions."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from flask import Flask
# Load the actual router file without resolving the root Flask app.py as "app".
from importlib.util import spec_from_file_location, module_from_spec
_spec = spec_from_file_location("forecast_read_router", Path(__file__).resolve().parents[1] / "fintrust_backend/app/routers/risk_ranking.py")
_module = module_from_spec(_spec)
_spec.loader.exec_module(_module)
router = _module.router
from research_routes import create_research_blueprint
from fintrust_client import FinTrustClientError

class Client:
    def __init__(self, api): self.api=api
    def research_get(self,path,params=None):
        r=self.api.get("/api/v1/research"+path,params=params)
        if r.status_code>=400:
            raise FinTrustClientError("upstream",status_code=r.status_code,detail=r.json())
        return r.json()

class ForecastReadTest(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.env=patch.dict(os.environ,{"FINTRUST_RISK_EXPORT_DIR":self.temp.name})
        self.env.start();self.addCleanup(self.env.stop)
        self.dir=Path(self.temp.name)
        self.row=dict(ticker="9001",target_quarter="2027Q1",analysis_mode="prospective",as_of="2026-12-10",
            cutoff="2026-12-10T05:41:38+08:00",preliminary=True,seen_in_training=False,n_events=4,eligible=True,
            headline=dict(index=33.1,level="low",drivers=[]),content=None,evidence=[])
        self.export=dict(version="fixture",scores=[self.row,{**self.row,"ticker":"9002","eligible":False,"headline":None,"reason":"incomplete"},
            {**self.row,"ticker":"9003","seen_in_training":True},{**self.row,"ticker":"9004","analysis_mode":"historical_backtest"}])
        (self.dir/"forecast_scores.json").write_text(json.dumps(self.export))
        (self.dir/"risk_scores.json").write_text(json.dumps(dict(version="historical",scores=[{"ticker":"9004","target_quarter":"2021Q4","headline":{"index":93.4}}])))
        app=FastAPI();app.include_router(router);self.api=TestClient(app)
        web=Flask(__name__);web.register_blueprint(create_research_blueprint(Client(self.api)));self.web=web.test_client()
    def test_original_rows(self):
        for ticker in ("9001","9002","9003"):
            a=self.api.get("/api/v1/research/risk/forecast/"+ticker)
            b=self.web.get("/api/research/risk/forecast/"+ticker)
            self.assertEqual(a.status_code,200);self.assertEqual(b.status_code,200)
            self.assertEqual(b.json["data"],a.json())
            self.assertEqual(a.json()["scores"],[r for r in self.export["scores"] if r["ticker"]==ticker])
            self.assertEqual(b.headers["Cache-Control"],"no-store")
    def test_modes_and_errors(self):
        self.assertEqual(self.web.get("/api/research/risk/forecast/9004").status_code,404)
        self.assertEqual(self.web.get("/api/research/risk/companies/9004").json["data"]["scores"][0]["headline"]["index"],93.4)
        self.assertEqual(self.web.get("/api/research/risk/forecast/abc").status_code,400)
        self.assertEqual(self.api.get("/api/v1/research/risk/forecast/abc").status_code,422)
        (self.dir/"forecast_scores.json").unlink()
        self.assertEqual(self.web.get("/api/research/risk/forecast/9001").status_code,503)
        (self.dir/"forecast_scores.json").write_text("{invalid")
        self.assertEqual(self.web.get("/api/research/risk/forecast/9001").status_code,503)
if __name__=="__main__":unittest.main()
