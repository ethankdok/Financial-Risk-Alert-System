"""Compare the hand-curated case events with what the MOPS downloader actually collected.

Purpose: (1) prove the downloader sees the announcements a person found by hand, (2) show which curated items can
never come from MOPS (news, company sites, foreign exchanges) so they are used as case evidence, not as features.

    python -m scripts.validate_curated_vs_mops --fresh fintrust_fresh --curated research/curated_event_candidates.jsonl --out data/validation

A curated item counts as matched when a MOPS row exists for the same company within +-4 days (curated dates are often the reposting site's date: real runs showed weekend and holiday shifts of 2-3 days) and the titles share enough characters. Day-only matches are reported
separately because several announcements can share a day.
"""
from __future__ import annotations

import argparse, csv, json
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlsplit

MOPS_LIKE = ("1458.com.tw", "goodinfo.tw", "moneydj.com", "mops.twse.com.tw")  # sites that mostly repost MOPS notices


def grams(t):
    t = "".join(ch for ch in str(t) if not ch.isspace())
    return {t[i:i + 2] for i in range(len(t) - 1)} or {t}


def sim(a, b):
    x, y = grams(a), grams(b)
    return len(x & y) / min(len(x), len(y))


def load_mops(root: Path):
    out: dict[str, list] = {}
    for f in sorted((root / "events").glob("*/*.json")):
        for r in json.loads(f.read_text(encoding="utf-8")):
            out.setdefault(f.parent.name, []).append((date.fromisoformat(r["published_at"][:10]), r["title"]))
    return out


def compare(curated, mops, status, min_sim=0.3, tol=4):
    rows = []
    for c in curated:
        d = date.fromisoformat(c["published_date"])
        cand = [(sim(c["title"], t), md, t) for md, t in mops.get(c["ticker"], []) if abs((md - d).days) <= tol]
        best = max(cand, default=None)
        mops_years = {f"mops:{c['ticker']}:{y}" for y in (d.year,)}
        st = ",".join(sorted({status.get(k, "not_collected") for k in mops_years}))
        host = urlsplit(c.get("source_url", "")).netloc.removeprefix("www.")
        verdict = ("matched" if best and best[0] >= min_sim else
                   "same_day_only" if cand else
                   "no_mops_data" if st not in ("parsed_unreconciled", "explicit_empty", "partial") else "not_in_mops")
        rows.append(dict(ticker=c["ticker"], date=c["published_date"], curated_title=c["title"], verdict=verdict,
                         mops_title=best[2] if best else "", similarity=round(best[0], 2) if best else "",
                         mops_year_status=st, source_host=host, likely_mops_repost=host in MOPS_LIKE))
    return rows


def summarize(rows):
    by = {}
    for r in rows:
        b = by.setdefault(r["ticker"], dict(curated=0, matched=0, same_day_only=0, not_in_mops=0, no_mops_data=0))
        b["curated"] += 1
        b[r["verdict"]] += 1
    miss = [r for r in rows if r["verdict"] == "not_in_mops" and r["likely_mops_repost"]]
    return dict(per_company=by, mops_repost_items_missing_from_mops=len(miss),
                note="not_in_mops items from non-MOPS hosts (news, company sites) are expected; "
                     "missing items from MOPS-repost hosts point at collection gaps (paging, failed years).")


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--fresh", required=True)
    a.add_argument("--curated", required=True)
    a.add_argument("--out", default="data/validation")
    x = a.parse_args()
    import sqlite3
    root = Path(x.fresh)
    status = {}
    if (root / "progress.sqlite3").exists():
        with sqlite3.connect(root / "progress.sqlite3") as c:
            status = dict(c.execute("SELECT key,status FROM jobs WHERE key LIKE 'mops:%'"))
    curated = [json.loads(l) for l in Path(x.curated).read_text(encoding="utf-8").splitlines() if l.strip()]
    rows = compare(curated, load_mops(root), status)
    out = Path(x.out)
    out.mkdir(parents=True, exist_ok=True)
    with (out / "curated_vs_mops.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    s = summarize(rows)
    (out / "summary.json").write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(s, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
