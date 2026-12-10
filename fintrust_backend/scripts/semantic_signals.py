"""語意訊號: which of a company's own MOPS announcements are close in meaning to a risk concept.

This is an explanation layer. It is NOT an input of the score (the ablation in scripts/semantic_ablation.py found no
reliable gain from adding it to the model), and nothing here is fitted on labels: eight fixed concepts, each described by
a few short phrases, and a pretrained Chinese sentence encoder that compares meaning.

For a record it stores, per concept, the closest similarity in the last 90 / 365 days and the announcements that are
close enough to show (original title, date, MOPS listing link; never body text). Similarity measures closeness of meaning,
not risk: the UI must say so. An announcement is listed under the one concept it is closest to, so no title repeats.

Serving: the encoder is loaded lazily, once per process, and only when FINTRUST_SEMANTIC is 1/on/true. If it cannot be
loaded the record gets `semantic: None` and the rest of the forecast is unaffected.
"""
from __future__ import annotations

import hashlib
import logging
import os
import threading
from datetime import timedelta

import numpy as np

from scripts import temporal_mining as tm

log = logging.getLogger("fintrust.semantic")

MODEL = "BAAI/bge-small-zh-v1.5"
THRESHOLD = 0.70   # from reading the nearest titles of two known cases: >= .70 was accurate, <= .65 mostly spurious
WINDOWS = (90, 365)
TOP = 3            # announcements shown per concept
TITLE_CAP = 400    # newest distinct titles of the longest window that are embedded per record

# What each concept means, in the words an announcement title would use. Authored once, not tuned on the labels.
ANCHORS = {
    "filing_correction": ["更正財務報告", "重編財務報表", "補充更正前次公告"],
    "auditor_control": ["更換簽證會計師", "內部控制缺失", "會計師出具保留意見"],
    "funding_pressure": ["資金貸與他人", "為他人背書保證", "辦理私募或發行可轉換公司債", "借款展期或逾期"],
    "litigation_penalty": ["提起訴訟或遭起訴", "遭主管機關裁罰", "檢調機關搜索約談"],
    "related_party": ["與關係人進行交易", "向關係人取得資產", "子公司資金往來"],
    "impairment_loss": ["認列資產減損損失", "呆帳或預期信用損失", "重大災害或停工損失"],
    "management_change": ["董事長或總經理異動", "財務主管或稽核主管異動", "董監事大量解任"],
    "clarification": ["澄清媒體報導", "重大傳聞說明"],
}
LABELS = {  # (zh, en) shown next to each axis
    "filing_correction": ("財報更正與重編", "Restated or corrected filings"),
    "auditor_control": ("簽證會計師與內部控制", "Auditor and internal control"),
    "funding_pressure": ("資金與籌資壓力", "Funding and financing pressure"),
    "litigation_penalty": ("訴訟與裁罰", "Litigation and penalties"),
    "related_party": ("關係人交易", "Related-party dealings"),
    "impairment_loss": ("減損與損失", "Impairments and losses"),
    "management_change": ("經營階層異動", "Management changes"),
    "clarification": ("媒體澄清", "Media clarifications"),
}
NOTE = "similarity compares the meaning of announcement titles with each concept; it is not a risk measure and is not part of the score"


class HashEncoder:
    """Deterministic stand-in with no download: hashed character bigrams. For tests and plumbing checks, says nothing about meaning."""
    dim = 256

    def __call__(self, texts):
        out = np.zeros((len(texts), self.dim))
        for i, s in enumerate(texts):
            for a, b in zip(s, s[1:]):
                out[i, int(hashlib.md5((a + b).encode()).hexdigest(), 16) % self.dim] += 1
        return out


def unit(v):
    v = np.asarray(v, float)
    return v / (np.linalg.norm(v) or 1.0)


def window(events, cutoff, days):
    hi = cutoff.astimezone(tm.TZ)
    return [e for e in events if hi - timedelta(days=days) < tm.t.timestamp(e) <= hi]


def best_axis(vecs, axes):
    """(best similarity, index of the best axis, per-axis max similarity) of each title vector against the axes (dict name -> anchor matrix)."""
    per_axis = np.stack([(vecs @ A.T).max(axis=1) for A in axes.values()], axis=1)  # titles x axes
    return per_axis.max(axis=1), per_axis.argmax(axis=1), per_axis


class Engine:
    """An encoder plus the anchor vectors and a small title cache (a company is often asked for twice)."""

    def __init__(self, encoder, model: str = MODEL, cache_size: int = 20000):
        self.encoder, self.model, self.cache_size = encoder, model, cache_size
        self.cache: dict[str, np.ndarray] = {}
        self.lock = threading.Lock()
        flat = [p for ps in ANCHORS.values() for p in ps]
        v = dict(zip(flat, map(unit, encoder(flat))))
        self.axes = {k: np.array([v[p] for p in ps]) for k, ps in ANCHORS.items()}

    def embed(self, texts):
        with self.lock:
            todo = [x for x in dict.fromkeys(texts) if x not in self.cache]
            for i in range(0, len(todo), 128):
                chunk = todo[i:i + 128]
                for x, v in zip(chunk, self.encoder(chunk)):
                    self.cache[x] = unit(v)
            if len(self.cache) > self.cache_size:  # simple bound: forget everything older than the newest request
                keep = {x: self.cache[x] for x in texts if x in self.cache}
                self.cache = keep
            return np.array([self.cache[x] for x in texts])


_ENGINE: Engine | None = None
_FAILED = False
_LOCK = threading.Lock()


def enabled() -> bool:
    return os.environ.get("FINTRUST_SEMANTIC", "").strip().lower() in ("1", "on", "true", "yes")


def load_fastembed(model: str):
    from fastembed import TextEmbedding  # onnxruntime, no torch
    cache = os.environ.get("FASTEMBED_CACHE_PATH")
    m = TextEmbedding(model_name=model, cache_dir=cache) if cache else TextEmbedding(model_name=model)
    return lambda texts: np.array(list(m.embed(list(texts))))


def default_engine():
    """The process-wide engine, or None when the feature is off or the model cannot be loaded (tried once per process)."""
    global _ENGINE, _FAILED
    if not enabled() or _FAILED:
        return None
    with _LOCK:
        if _ENGINE is None and not _FAILED:
            model = os.environ.get("FINTRUST_SEMANTIC_MODEL", MODEL)
            try:
                _ENGINE = Engine(load_fastembed(model), model)
            except Exception as exc:  # missing package, model not in the cache, no network: the forecast still works without it
                _FAILED = True
                log.warning("semantic signals unavailable: %s", exc)
    return _ENGINE


def reset_default_engine():
    global _ENGINE, _FAILED
    with _LOCK:
        _ENGINE, _FAILED = None, False


def signals(events, cutoff, engine: Engine, threshold: float = THRESHOLD, top: int = TOP):
    """The `semantic` block of a forecast record, from the announcements before `cutoff`. Never contains body text."""
    rows = sorted(window(events, cutoff, max(WINDOWS)), key=tm.t.timestamp, reverse=True)
    seen, uniq = set(), []
    for e in rows:  # newest first: a repeated title keeps its latest announcement
        k = tm.clean_title(e)
        if k not in seen:
            seen.add(k)
            uniq.append((k, e))
    uniq = uniq[:TITLE_CAP]
    names = list(ANCHORS)
    out = dict(model=engine.model, threshold=threshold, windows=list(WINDOWS), n_titles=len(uniq), note=NOTE, axes=[])
    if uniq:
        vecs = engine.embed([k for k, _ in uniq])
        best, arg, per_axis = best_axis(vecs, engine.axes)
        hi = cutoff.astimezone(tm.TZ)
        age = np.array([(hi - tm.t.timestamp(e)).total_seconds() / 86400 for _, e in uniq])
    for j, name in enumerate(names):
        zh, en = LABELS[name]
        ax = dict(axis=name, label_zh=zh, label_en=en, n_close=0, matches=[])
        for d in WINDOWS:
            ax[f"similarity_{d}"] = None
            if uniq:
                m = age < d
                if m.any():
                    ax[f"similarity_{d}"] = round(float(per_axis[m, j].max()), 3)
        if uniq:
            idx = [i for i in range(len(uniq)) if arg[i] == j and best[i] >= threshold]
            idx.sort(key=lambda i: (-best[i], age[i]))
            ax["n_close"] = len(idx)
            for i in idx[:top]:
                e = uniq[i][1]
                ax["matches"].append(dict(title=e["title"], published_at=tm.t.timestamp(e).isoformat(), source_url=e.get("source_url"),
                                          similarity=round(float(best[i]), 3)))
        out["axes"].append(ax)
    return out
