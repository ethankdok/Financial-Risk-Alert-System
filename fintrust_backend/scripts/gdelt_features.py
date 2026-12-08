"""Numeric news-tone features from GDELT GKG metadata (no article text is stored or used).

Input : <fresh>/gdelt_news_candidates.jsonl written by research/fresh_downloader/download_news.py --execute
        (one row per company-article: first_seen_at, domain, tone = GKG V2Tone string).
Output: per sample, as-of-cutoff columns gd_*  (window counts and tone averages).

V2Tone = tone,positive,negative,polarity,activity,self_group_density,word_count (comma separated).
first_seen_at is GDELT's own ingestion time, so using it as the as-of clock cannot leak later articles.
GDELT matches company *English organisation names* from a reviewed alias list, so counts are lower bounds
and small caps may have no articles at all: missing means "not observed", never "zero news".
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

WINDOWS = (30, 90, 180, 365)
TONE_FIELDS = ("tone", "pos", "neg", "polarity")


def parse_tone(s):
    try:
        v = [float(x) for x in str(s).split(",")]
    except ValueError:
        return None
    return dict(zip(("tone", "pos", "neg", "polarity", "activity", "selfgroup", "words"), v)) if len(v) >= 4 else None


def load_gdelt(root: Path):
    """ticker -> list of dict(ts, domain, url, tone...). Missing file -> empty dict (feature set simply absent)."""
    f = Path(root) / "gdelt_news_candidates.jsonl"
    out: dict[str, list] = {}
    if not f.exists():
        return out
    seen = set()
    for line in f.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        r = json.loads(line)
        tone = parse_tone(r.get("tone"))
        if tone is None or not r.get("first_seen_at"):
            continue
        key = (r["ticker"], r.get("source_url"))
        if key in seen:  # the same article can appear once per matching alias
            continue
        seen.add(key)
        out.setdefault(r["ticker"], []).append(dict(ts=datetime.fromisoformat(r["first_seen_at"]), domain=r.get("domain", ""), **tone))
    return out


def gdelt_columns():
    cols = []
    for d in WINDOWS:
        cols += [f"gd_w{d}_n", f"gd_w{d}_domains", f"gd_w{d}_neg_share"] + [f"gd_w{d}_mean_{k}" for k in TONE_FIELDS]
    return cols


def gdelt_asof(rows, cutoff: datetime, months=24):
    """Only articles first seen <= cutoff, inside the same 24-month window as the other features."""
    out = {c: np.nan for c in gdelt_columns()}
    lo = cutoff - timedelta(days=round(months * 30.4))
    use = [r for r in rows if lo <= r["ts"] <= cutoff]
    out["gd_total_n"] = len(use)
    for d in WINDOWS:
        w = [r for r in use if r["ts"] > cutoff - timedelta(days=d)]
        out[f"gd_w{d}_n"] = len(w)  # a real count, 0 when GDELT saw nothing in a window it covers
        if not w:
            continue
        out[f"gd_w{d}_domains"] = len({r["domain"] for r in w})
        out[f"gd_w{d}_neg_share"] = float(np.mean([r["tone"] < 0 for r in w]))
        for k in TONE_FIELDS:
            out[f"gd_w{d}_mean_{k}"] = float(np.mean([r[k] for r in w]))
    return out
