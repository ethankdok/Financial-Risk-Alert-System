"""Write the records of a forecast_scores.json (made by scripts.score_quarter) into the Firestore collection the web service reads.

    python -m scripts.seed_forecast_store --file data/model_export/forecast_scores.json [--dry-run]
Project and credentials come from the environment (GOOGLE_CLOUD_PROJECT, gcloud auth application-default login). Existing documents with the
same id (<ticker>_<quarter>) are replaced; nothing else is touched.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from scripts.forecast_store import FirestoreForecastStore


def seed(path: Path, store, dry_run: bool = False) -> list[str]:
    rows = json.loads(Path(path).read_text(encoding="utf-8")).get("scores", [])
    ids = []
    for r in rows:
        if not (isinstance(r, dict) and r.get("ticker") and r.get("target_quarter") and r.get("generated_at")):
            continue
        ids.append(FirestoreForecastStore.doc_id(r["ticker"], r["target_quarter"]))
        if not dry_run:
            store.put(r)
    return ids


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--file", default="data/model_export/forecast_scores.json")
    a.add_argument("--dry-run", action="store_true")
    x = a.parse_args()
    ids = seed(Path(x.file), None if x.dry_run else FirestoreForecastStore(), x.dry_run)
    print(("would write " if x.dry_run else "wrote ") + f"{len(ids)} records: " + ", ".join(ids))


if __name__ == "__main__":
    main()
