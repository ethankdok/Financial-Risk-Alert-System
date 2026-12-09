"""Copy the exported model files from a Cloud Storage bucket into FINTRUST_RISK_EXPORT_DIR when the service starts.

The model files are not in Git (private, tied to the training export). Upload them once:
    gcloud storage cp data/model_export/model_headline.joblib data/model_export/model_content.joblib \
        data/model_export/model_card.json data/model_export/risk_scores.json gs://<bucket>/<prefix>/
and set FINTRUST_MODEL_BUCKET=<bucket> (FINTRUST_MODEL_PREFIX defaults to model_export/). Without the variable nothing happens, so local
runs keep using the folder as it is. A file that is already there with the same size is not downloaded again.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

REQUIRED = ("model_headline.joblib", "model_card.json", "risk_scores.json")
OPTIONAL = ("model_content.joblib",)
log = logging.getLogger(__name__)


def sync(dest: Path, bucket: str | None = None, prefix: str | None = None, client=None) -> dict:
    """{file name: 'downloaded' | 'present' | 'missing'} ; {} when no bucket is configured. Never raises: the API reports a missing
    export as 503 with an explanation, which is easier to act on than a service that does not start."""
    bucket = bucket or os.getenv("FINTRUST_MODEL_BUCKET")
    if not bucket:
        return {}
    prefix = (prefix if prefix is not None else os.getenv("FINTRUST_MODEL_PREFIX") or "model_export/").lstrip("/")
    prefix = prefix if not prefix or prefix.endswith("/") else prefix + "/"
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    result = {}
    try:
        if client is None:
            from google.cloud import storage
            client = storage.Client()
        box = client.bucket(bucket)
        for name in REQUIRED + OPTIONAL:
            blob = box.blob(prefix + name)
            if not blob.exists():
                result[name] = "missing"
                (log.error if name in REQUIRED else log.warning)("model file gs://%s/%s%s not found", bucket, prefix, name)
                continue
            blob.reload()
            target = dest / name
            if target.is_file() and target.stat().st_size == blob.size:
                result[name] = "present"
                continue
            tmp = target.with_suffix(target.suffix + ".part")
            blob.download_to_filename(str(tmp))
            os.replace(tmp, target)
            result[name] = "downloaded"
    except Exception:  # network, permission, bad bucket name
        log.exception("model sync from gs://%s failed", bucket)
        for name in REQUIRED + OPTIONAL:
            result.setdefault(name, "missing" if not (dest / name).is_file() else "present")
    log.info("model sync: %s", result)
    return result


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print(sync(Path(os.getenv("FINTRUST_RISK_EXPORT_DIR") or "data/model_export")))
