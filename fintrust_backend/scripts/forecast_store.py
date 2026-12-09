"""Where forecast records live: a JSON file (local runs) or Firestore (Cloud Run, shared by every instance and kept across restarts).

Both stores have the same small interface that scripts.score_quarter.score_company uses:
    get(ticker, target) -> dict | None      put(record)
and the read API uses for_ticker(ticker) and meta(rows). Selected by FINTRUST_FORECAST_STORE=file|firestore (default file).
Firestore: collection FINTRUST_FORECAST_COLLECTION (default forecast_scores), document id "<ticker>_<target>", the record itself as the document.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

# The read path imports nothing heavy (no model code): the web API only reads records. Writing goes through score_quarter.


def _meta(rows):
    from scripts import export_model as em
    from scripts.score_quarter import NOTE
    made = max((r.get("generated_at") or "" for r in rows), default=None) or None
    return dict(version=em.MODEL_VERSION, generated_at=made, index_basis=NOTE)


class FileForecastStore:
    def __init__(self, export_dir: Path):
        self.export_dir = Path(export_dir)

    def get(self, ticker: str, target: str):
        try:
            return next(r for r in self._doc()["scores"] if r.get("ticker") == ticker and r.get("target_quarter") == target)
        except (ValueError, StopIteration, OSError):
            return None

    def put(self, record: dict):
        from scripts.score_quarter import save
        save(self.export_dir, [record], record["target_quarter"])

    def _doc(self):
        f = self.export_dir / "forecast_scores.json"
        data = json.loads(f.read_text(encoding="utf-8"))  # OSError / ValueError reach the caller: the API turns them into 503
        if not isinstance(data, dict) or not isinstance(data.get("scores"), list):
            raise ValueError("invalid forecast export")
        return data

    def for_ticker(self, ticker: str):
        return [r for r in self._doc()["scores"] if isinstance(r, dict) and str(r.get("ticker")) == ticker]

    def meta(self, rows):
        d = self._doc()
        return dict(version=d.get("version"), generated_at=d.get("generated_at"), index_basis=d.get("index_basis"))


class FirestoreForecastStore:
    def __init__(self, client=None, collection: str | None = None):
        if client is None:
            from google.cloud import firestore
            client = firestore.Client(project=os.getenv("GOOGLE_CLOUD_PROJECT") or None)
        self.collection = client.collection(collection or os.getenv("FINTRUST_FORECAST_COLLECTION") or "forecast_scores")

    @staticmethod
    def doc_id(ticker: str, target: str) -> str:
        return f"{ticker}_{target}"

    def get(self, ticker: str, target: str):
        snap = self.collection.document(self.doc_id(ticker, target)).get()
        return snap.to_dict() if snap.exists else None

    def put(self, record: dict):
        self.collection.document(self.doc_id(record["ticker"], record["target_quarter"])).set(record)

    def for_ticker(self, ticker: str):
        return [d.to_dict() for d in self.collection.where("ticker", "==", ticker).stream()]

    def meta(self, rows):
        return _meta(rows)


def get_store(export_dir: Path):
    kind = (os.getenv("FINTRUST_FORECAST_STORE") or "file").lower()
    if kind == "firestore":
        return _firestore_singleton()
    if kind != "file":
        raise ValueError("FINTRUST_FORECAST_STORE must be file or firestore")
    return FileForecastStore(export_dir)


_FIRESTORE = None


def _firestore_singleton():
    global _FIRESTORE
    if _FIRESTORE is None:
        _FIRESTORE = FirestoreForecastStore()
    return _FIRESTORE
