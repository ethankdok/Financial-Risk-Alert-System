"""Flask read/proxy routes for the historical research API (Phase 4).

Flask only validates and forwards; every research calculation stays in the FastAPI service. Query parameters are
whitelisted per route, tickers and run ids are pattern-checked, the browser can never persist a run, and FastAPI
error statuses (404 / 409 / 422 / 503) are passed through with their structured detail.
"""

from __future__ import annotations

import json
import re
from typing import Any

from fintrust_client import FinTrustClient, FinTrustClientError

_TICKER = re.compile(r"^\d{4,6}$")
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

    # Disclosure radar uses the same research namespace as the existing read-only proxy.
    # The original RF7 routes are deliberately untouched.
    def risk_forward(path: str):
        try:
            data = get_client().research_get(path)
            if isinstance(data, dict) and data.get("success") is True and "data" in data:
                data = data["data"]
            response = respond({"success": True, "data": data})
            response.headers["Cache-Control"] = "no-store"
            return response
        except FinTrustClientError as exc:
            # A missing upstream router is different from a company absent from an export.
            detail = exc.detail.get("detail") if isinstance(exc.detail, dict) else exc.detail
            if exc.status_code == 404 and (detail is None or detail == "Not Found"):
                if path == "/risk/model-card":
                    return respond({"success": False, "error": "Model not exported", "status_code": 503}, 503)
                try:
                    get_client().research_get("/risk/model-card")
                except FinTrustClientError as card_error:
                    if card_error.status_code in (404, 503):
                        return respond({"success": False, "error": "Model not exported", "status_code": 503}, 503)
                    return failure(card_error)
            return failure(exc)

    @blueprint.get("/api/research/risk/companies/<ticker>")
    def research_risk_company(ticker: str):
        if not _TICKER.fullmatch(ticker):
            return invalid("Invalid ticker.")
        return risk_forward(f"/risk/companies/{ticker}")

    @blueprint.get("/api/research/risk/model-card")
    def research_risk_model_card():
        return risk_forward("/risk/model-card")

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

    @blueprint.get("/api/research/runs/<run_id>")
    def research_run(run_id: str):
        if not _RUN_ID.fullmatch(run_id):
            return invalid("Invalid run id.")
        return forward(f"/runs/{run_id}")

    return blueprint
