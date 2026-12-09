"""Flask read/proxy routes for the historical research API (Phase 4).

Flask only validates and forwards; every research calculation stays in the FastAPI service. Query parameters are
whitelisted per route, tickers and run ids are pattern-checked, the browser can never persist a run, and FastAPI
error statuses (404 / 409 / 422 / 503) are passed through with their structured detail.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from fintrust_client import FinTrustClient, FinTrustClientError
from rate_limit import client_ip, forecast_limits

_TICKER = re.compile(r"^\d{4,6}$")
_QUARTER = re.compile(r"^\d{4}Q[1-4]$")
_RUN_ID = re.compile(r"^rrun1_[0-9a-f]{32}$")
_MODE_PARAMS = ("analysis_mode", "cutoff_at")
_VIEWS = {
    "timeline": _MODE_PARAMS + ("evidence_tier", "limit", "offset"),
    "restatement-bridge": _MODE_PARAMS + ("scope",),
    "feature-registry": _MODE_PARAMS,
    "source-discrepancies": _MODE_PARAMS,
    "text-readiness": _MODE_PARAMS,
}
_COMPUTE_FIELDS = ("ticker", "analysis_mode", "cutoff_at", "start_year", "end_year", "version_policy")
_LITERATURE_QUERY = _MODE_PARAMS + ("version_policy", "start_year", "end_year")
_LITERATURE_ACTIONS = {"compute": _COMPUTE_FIELDS + ("model_ids",), "compare": _COMPUTE_FIELDS}


def create_research_blueprint(client: FinTrustClient | None = None):
    from flask import Blueprint, Response, request

    blueprint = Blueprint("research_proxy", __name__)

    def get_client() -> FinTrustClient:
        return client or FinTrustClient()

    def respond(payload: Any, status: int = 200):
        return Response(json.dumps(payload, ensure_ascii=False), status=status, mimetype="application/json; charset=utf-8")

    def failure(error: FinTrustClientError):
        status = error.status_code if error.status_code and error.status_code >= 400 else 502
        detail = error.detail.get("detail", error.detail) if isinstance(error.detail, dict) else error.detail
        return respond({"success": False, "error": str(error), "detail": detail, "status_code": status}, status)

    def invalid(message: str):
        return respond({"success": False, "error": message, "status_code": 400}, 400)

    def forward(path: str, allowed: tuple[str, ...] = ()):
        params = {key: request.args.get(key) for key in allowed if request.args.get(key) not in (None, "")}
        try:
            return respond({"success": True, "data": get_client().research_get(path, params)})
        except FinTrustClientError as exc:
            return failure(exc)

    @blueprint.get("/api/research/health")
    def research_health():
        return forward("/health")

    @blueprint.get("/api/research/cases")
    def research_cases():
        return forward("/cases")

    @blueprint.get("/api/research/cases/<ticker>")
    def research_case(ticker: str):
        if not _TICKER.fullmatch(ticker):
            return invalid("Invalid ticker.")
        return forward(f"/cases/{ticker}")

    @blueprint.get("/api/research/cases/<ticker>/<view>")
    def research_view(ticker: str, view: str):
        if not _TICKER.fullmatch(ticker) or view not in _VIEWS:
            return invalid("Invalid ticker or research view.")
        return forward(f"/cases/{ticker}/{view}", _VIEWS[view])

    @blueprint.post("/api/research/financial-signals/compute")
    def research_compute():
        payload = request.get_json(silent=True) or {}
        if not isinstance(payload, dict) or not _TICKER.fullmatch(str(payload.get("ticker", ""))):
            return invalid("Invalid ticker.")
        body = {key: payload[key] for key in _COMPUTE_FIELDS if payload.get(key) not in (None, "")}
        try:
            return respond({"success": True, "data": get_client().research_compute(body)})
        except FinTrustClientError as exc:
            return failure(exc)

    @blueprint.get("/api/research/literature/models")
    def research_literature_models():
        return forward("/literature/models")

    @blueprint.get("/api/research/cases/<ticker>/literature/coverage")
    def research_literature_coverage(ticker: str):
        if not _TICKER.fullmatch(ticker):
            return invalid("Invalid ticker.")
        return forward(f"/cases/{ticker}/literature/coverage", _LITERATURE_QUERY)

    @blueprint.post("/api/research/literature/<action>")
    def research_literature(action: str):
        payload = request.get_json(silent=True) or {}
        if action not in _LITERATURE_ACTIONS:
            return invalid("Invalid literature action.")
        if not isinstance(payload, dict) or not _TICKER.fullmatch(str(payload.get("ticker", ""))):
            return invalid("Invalid ticker.")
        body = {key: payload[key] for key in _LITERATURE_ACTIONS[action] if payload.get(key) not in (None, "")}
        try:
            return respond({"success": True, "data": get_client().research_literature(action, body)})
        except FinTrustClientError as exc:
            return failure(exc)

    @blueprint.get("/api/research/risk/model-card")
    def research_risk_model_card():
        return forward("/risk/model-card")

    @blueprint.get("/api/research/risk/ranking")
    def research_risk_ranking():
        if not _QUARTER.fullmatch(request.args.get("target_quarter", "2000Q1")) or request.args.get("model", "headline") not in ("headline", "content"):
            return invalid("Invalid target_quarter or model.")
        return forward("/risk/ranking", ("industry", "target_quarter", "model", "limit"))

    @blueprint.get("/api/research/risk/companies/<ticker>")
    def research_risk_company(ticker: str):
        if not _TICKER.fullmatch(ticker):
            return invalid("Invalid ticker.")
        return forward(f"/risk/companies/{ticker}")

    @blueprint.get("/api/research/risk/forecast/<ticker>")
    def research_risk_forecast(ticker: str):
        if not _TICKER.fullmatch(ticker):
            return invalid("Invalid ticker.")
        response = forward(f"/risk/forecast/{ticker}")
        response.headers["Cache-Control"] = "no-store"
        return response

    new_queries, any_request = forecast_limits()

    def too_many(seconds: int, visitor: str = ""):
        logging.getLogger(__name__).warning("forecast rate limit reached for visitor key %s", visitor)  # shows whether the key is a real visitor, see docs/forecast-deploy.md
        response = respond({"success": False, "error": "rate_limited", "detail": "查詢次數過多，請稍後再試", "status_code": 429}, 429)
        response.headers["Retry-After"] = str(max(1, seconds))
        response.headers["Cache-Control"] = "no-store"
        return response

    def forecast_job_proxy(method, path, params=None, visitor=None):
        try:
            data = get_client().request(method, "/api/v1/research/risk/forecast/" + path, params=params)
            if visitor and isinstance(data, dict) and data.get("status") in ("queued", "running"):
                new_queries.hit(visitor)  # only a download that really starts is counted; a stored result is free
            response = respond({"success": True, "data": data})
            response.headers["Cache-Control"] = "no-store"
            return response
        except FinTrustClientError as exc:
            return failure(exc)

    @blueprint.post("/api/research/risk/forecast/<ticker>/jobs")
    def start_forecast_job(ticker):
        target = request.args.get("target_quarter", "")
        if not _TICKER.fullmatch(ticker) or not _QUARTER.fullmatch(target):
            return invalid("Invalid ticker or target_quarter.")
        visitor = client_ip(request.headers, request.remote_addr)
        wait = max(any_request.retry_after(visitor), new_queries.retry_after(visitor))
        if wait:
            return too_many(wait, visitor)
        any_request.hit(visitor)
        return forecast_job_proxy("POST", ticker + "/jobs", {"target_quarter": target}, visitor)

    @blueprint.get("/api/research/risk/forecast/jobs/<job_id>")
    def read_forecast_job(job_id):
        if not re.fullmatch(r"[a-f0-9]{32}", job_id):
            return invalid("Invalid job id.")
        visitor = client_ip(request.headers, request.remote_addr)
        if any_request.retry_after(visitor):
            return too_many(any_request.retry_after(visitor), visitor)
        any_request.hit(visitor)
        return forecast_job_proxy("GET", "jobs/" + job_id)

    @blueprint.post("/api/research/risk/forecast/jobs/<job_id>/cancel")
    def stop_forecast_job(job_id):
        if not re.fullmatch(r"[a-f0-9]{32}", job_id):
            return invalid("Invalid job id.")
        return forecast_job_proxy("POST", "jobs/" + job_id + "/cancel")

    @blueprint.get("/api/research/runs/<run_id>")
    def research_run(run_id: str):
        if not _RUN_ID.fullmatch(run_id):
            return invalid("Invalid run id.")
        return forward(f"/runs/{run_id}")

    return blueprint
