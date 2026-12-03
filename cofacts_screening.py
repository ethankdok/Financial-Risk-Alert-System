"""Cofacts Taiwan message screening, separate from official factual verdicts."""
import gzip
import hashlib
import json
import math
import os
import re
import unicodedata
from collections import Counter
from functools import lru_cache
from pathlib import Path

SHA256 = "2945e6bf6e370eea524136c658ca2f3a7521b92fb86722ec29b352e1607f619c"
MODEL_PATH = Path(__file__).resolve().parent / "models" / "cofacts_svm.json.gz"

@lru_cache(maxsize=1)
def load_model():
    path = Path(os.getenv("FINTRUST_COFACTS_MODEL_PATH", str(MODEL_PATH)))
    if not path.is_file():
        return None
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != SHA256:
        raise ValueError("Cofacts model digest mismatch")
    model = json.loads(gzip.decompress(raw))
    if model.get("schema") != "fintrust-cofacts-svm-v1":
        raise ValueError("Unsupported Cofacts model schema")
    return model

def normalize(text):
    text = unicodedata.normalize("NFKC", text).lower()
    return re.sub(r"\s+", "", re.sub(r"https?://\S+|www\.\S+", " ", text))

def score_with_evidence(text, model):
    counts = Counter(text[i:i+n] for n in (2, 3) for i in range(len(text)-n+1))
    norm_sq = dot = 0.0
    contributions = []
    terms = model["terms"]
    for term, count in counts.items():
        if term in terms:
            idf, coef = terms[term]
            weight = (1 + math.log(count)) * idf
            norm_sq += weight * weight
            dot += weight * coef
            if coef != 0:
                contributions.append((term, weight * coef, count))
    if norm_sq == 0:
        return None, []
    norm = math.sqrt(norm_sq)
    evidence = []
    for direction, items in (
        ("rumor_like", sorted((x for x in contributions if x[1] > 0), key=lambda x: (-x[1], x[0]))),
        ("non_rumor_like", sorted((x for x in contributions if x[1] < 0), key=lambda x: (x[1], x[0]))),
    ):
        for term, value, count in items[:5]:
            pos = text.index(term)
            evidence.append({"term": term, "contribution": round(value / norm, 8),
                             "count": count, "direction": direction,
                             "normalized_excerpt": text[max(0, pos-12):pos+len(term)+12]})
    return model["intercept"] + dot / norm, evidence

def score_text(text, model):
    return score_with_evidence(text, model)[0]

def screen(text):
    model = load_model()
    if model is None:
        return {"status": "unavailable"}
    norm = normalize(text)
    truncated = len(norm) > 1500
    score, evidence = score_with_evidence(norm[:1500], model) if len(norm) >= 12 else (None, [])
    if score is None:
        return {"status": "insufficient_text", "truncated": truncated}
    return {"status": "screened", "model": "Cofacts TF-IDF + Linear SVM", "model_version": "cofacts-svm-v1",
            "label": "rumor_like" if score >= model["threshold"] else "non_rumor_like",
            "decision_margin": round(score, 6), "threshold": model["threshold"], "truncated": truncated,
            "feature_evidence": evidence, "explanation_method": "tfidf_weight_times_linear_svm_coefficient",
            "train_count": model["train_n"], "test_count": model["test_n"],
            "source": model["source"], "attribution": model["attribution"],
            "scope": "Cofacts financial-keyword LINE messages; not a factual verdict or probability"}
