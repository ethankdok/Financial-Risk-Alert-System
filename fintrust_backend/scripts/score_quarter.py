"""Score a (company, target quarter) that is not in the research sample, e.g. 2027Q1, with the exported models.

Same feature code as training (scripts.temporal_mining.sample_row), same models (model_*.joblib), same index scale (the
reference scores in model_card.json). The only difference is the information cut-off: a live score uses the announcements
published up to --as-of (default today) instead of the day before the target quarter. While --as-of is earlier than that
day the record is marked preliminary: the last weeks of the 30-day window are not there yet.

Run from fintrust_backend:
    # 1) download the MOPS announcement lists of these companies for the window (slow, polite: one request every --delay s)
    python -m scripts.score_quarter --fresh fintrust_live --target 2027Q1 --tickers 2330 2317 --fetch
    # 2) score (also works without --fetch when the folder is already up to date)
    python -m scripts.score_quarter --fresh fintrust_live --models data/model_export --target 2027Q1 --tickers 2330 2317

One company on demand (what a web request calls): score_company(ticker, target, fresh, models) returns the stored record when it
is younger than max_age_hours, otherwise downloads the MOPS lists, scores, stores and returns it. `--live` does the same from the shell.

Writes/updates <models>/forecast_scores.json (never risk_scores.json, which holds the historical back-test).
Record fields: analysis_mode (prospective | historical_backtest), cutoff (ISO 8601, +08:00), generated_at, preliminary, seen_in_training,
n_events, headline / content ({score, index, level, drivers}; null when the model cannot score the company), evidence (the
announcements used: title, date, source_url, event_type, topics; no announcement body text), semantic (only when FINTRUST_SEMANTIC is
on: per risk concept the closest similarity of the announcement titles and the announcements close enough to show; explanation only,
not a model input; null when the encoder could not be loaded).
A company is scored only when every month of the window is covered by a complete MOPS download; otherwise the record says why
and has no score. The content model needs fetched announcement bodies (scripts fetch_details) and is left out when there are none.
The index is a relative position among the validation sample, not a probability and not a market-wide percentile.
"""
from __future__ import annotations

import argparse, csv, datetime as dt, importlib.util, json, os, re, sys, threading
from pathlib import Path

from scripts import export_model as em
from scripts import semantic_signals as ss
from scripts import temporal_mining as tm
from scripts.temporal_backfill import quarter_cutoff

TARGET = __import__("re").compile(r"^\d{4}Q[1-4]$")
META = {"ticker", "target_quarter", "y", "industry", "cutoff", "eligible", "source_coverage", "coverage_blockers", "fin_period"}  # labels / bookkeeping, not features
NOTE = ("index = position of the model score among the out-of-fold scores of the research sample (50 typical, 95+ top 5% of that "
        "sample). Relative early-warning signal, not a probability, not a market-wide percentile.")


_MODEL_CACHE: dict = {}


def load_models(export_dir: Path):
    """Both model files; models exported with `python -m scripts.export_model` before the fix were pickled as __main__.Bundle.
    Loaded once per file version (path, size, mtime): a web service scores many companies without re-reading the joblib files."""
    import joblib
    import __main__
    if not hasattr(__main__, "Bundle"):
        __main__.Bundle = em.Bundle
    out = {}
    for key in ("headline", "content"):
        f = export_dir / f"model_{key}.joblib"
        if f.is_file():
            st = f.stat()
            token = (str(f.resolve()), st.st_size, st.st_mtime_ns)
            if _MODEL_CACHE.get(key, (None,))[0] != token:
                _MODEL_CACHE[key] = (token, joblib.load(f)["bundle"])
            out[key] = _MODEL_CACHE[key][1]
    if not out:
        raise FileNotFoundError(f"no model_*.joblib in {export_dir}; run scripts.export_model first")
    return out


def cutoff_for(target: str, as_of):
    """(cutoff used for the features, preliminary?). as_of=None or later than the research cut-off means the research rule."""
    full = quarter_cutoff(target)
    if as_of is None:
        return full, False
    cut = min(dt.datetime.combine(as_of, dt.time(23, 59, 59, 999999), tm.TZ), dt.datetime.now(tm.TZ))  # today: up to this moment
    return (full, False) if cut >= full else (cut, True)


def score_live(fresh: Path, export_dir: Path, tickers, target: str, as_of: dt.date | None = None, months: int = 24,
               body_cap: int = 15, financials=None, semantic=None):
    """semantic: None = the process-wide engine when FINTRUST_SEMANTIC is on (else no `semantic` key); False = never; or an Engine."""
    if not TARGET.match(target):
        raise ValueError("target must look like 2027Q1")
    if not (fresh / "cohort.csv").exists():  # load_fresh reads it; a live folder has no labels, only the companies asked for
        _write_cohort(fresh, tickers, target)
    cohort, events, status = tm.load_fresh(fresh, set(tickers))
    fin = tm.load_financials(financials)
    models = load_models(export_dir)
    card = json.loads((export_dir / "model_card.json").read_text(encoding="utf-8"))
    trained = {r["ticker"] for r in json.loads((export_dir / "risk_scores.json").read_text(encoding="utf-8"))["scores"]}
    cutoff, preliminary = cutoff_for(target, as_of)
    engine = None if semantic is False else (semantic or ss.default_engine())
    want_semantic = semantic is not False and (semantic is not None or ss.enabled())
    records = []
    generated = dt.datetime.now(tm.TZ).isoformat(timespec="seconds")
    for tk in tickers:
        row, ev = tm.sample_row(dict(ticker=tk, target_quarter=target, y=0, industry=""), events, fin, status, months, ("mops",),
                                None, body_cap, cutoff=cutoff)
        rec = dict(ticker=tk, target_quarter=target, analysis_mode=mode_of(target, generated[:10]),
                   as_of=cutoff.date().isoformat(), cutoff=cutoff.isoformat(), generated_at=generated, preliminary=preliminary,
                   seen_in_training=tk in trained, n_events=row["n_events"], eligible=bool(row["eligible"]), reason=None,
                   headline=None, content=None, evidence=evidence_of(ev))
        if not row["eligible"]:
            rec["reason"] = ("no MOPS announcements in the window" if not row["n_events"] else
                             "MOPS download incomplete for: " + (row["coverage_blockers"] or "unknown"))
            records.append(rec)
            continue
        if want_semantic:  # explanation only, never a model input; None when the encoder could not be loaded
            rec["semantic"] = ss.signals(ev, cutoff, engine) if engine else None
        doc = " ".join(tm.clean_title(e) for e in ev)
        for key, bundle in models.items():
            if key == "content" and row.get("bd_n_bodies", 0) < 1:
                continue  # content model only for companies with usable announcement bodies
            score = float(bundle.score([row], [doc])[0])
            idx = em.to_index(score, card["models"][key]["reference_scores"])
            rec[key] = dict(score=round(score, 4), index=idx, level=em.level_of(idx), drivers=bundle.drivers(row, doc),
                           features=bundle.feature_detail(row, doc))
        records.append(rec)
    return records


def mode_of(target: str, generated_date: str) -> str:
    """prospective while the target quarter has not ended (its outcome cannot be known); otherwise a replay of the past."""
    return "prospective" if dt.date.fromisoformat(generated_date) <= tm.quarter_end(target) else "historical_backtest"


def evidence_of(events, cap=300):
    """The announcements the features were computed from, newest first. Titles and listing links only, never body text."""
    rows = sorted(events, key=tm.t.timestamp, reverse=True)[:cap]
    return [dict(title=e["title"], published_at=tm.t.timestamp(e).isoformat(), source_url=e.get("source_url"),
                 event_type=e.get("category"), topics=e.get("topics", [])) for e in rows]


def compare_features(row: dict, csv_path: Path, tol: float = 1e-9):
    """Train/serve parity: the live-path row against the same sample's row in a samples_features.csv written by temporal_mining."""
    ref = next((r for r in csv.DictReader(open(csv_path, encoding="utf-8-sig"))
                if r["ticker"] == row["ticker"] and r["target_quarter"] == row["target_quarter"]), None)
    if ref is None:
        raise LookupError(f"{row['ticker']} {row['target_quarter']} not in {csv_path}")
    bad, checked = [], 0
    for k, v in row.items():
        if k not in ref or k in META:
            continue
        a, b = tm.num(v), tm.num(ref[k])
        if a == a or b == b:  # at least one is a number
            checked += 1
            if not (a == a and b == b and abs(a - b) <= tol * max(1.0, abs(b))):
                bad.append((k, v, ref[k]))
    return dict(checked=checked, mismatched=bad)


def parity_check(fresh: Path, export_dir: Path, ticker: str, target: str, features_csv: Path, months: int = 24, body_cap: int = 15):
    """Rebuild one research sample through the live code path (research cut-off) and compare it with the row the models were
    trained on; then score both with the saved final models. The scores must be identical (final-model output, not out-of-fold)."""
    cohort, events, status = tm.load_fresh(fresh)
    row, ev = tm.sample_row(dict(ticker=ticker, target_quarter=target, y=0, industry=""), events, {}, status, months, ("mops",), None,
                            body_cap, cutoff=cutoff_for(target, None)[0])
    cmp = compare_features(row, features_csv)
    ref = next(r for r in csv.DictReader(open(features_csv, encoding="utf-8-sig")) if r["ticker"] == ticker and r["target_quarter"] == target)
    doc = " ".join(tm.clean_title(e) for e in ev)
    scores = {}
    for key, b in load_models(export_dir).items():
        if key == "content" and row.get("bd_n_bodies", 0) < 1:
            continue
        scores[key] = dict(live_path=float(b.score([row], [doc])[0]), training_row=float(b.score([ref], [doc])[0]))
        scores[key]["identical"] = abs(scores[key]["live_path"] - scores[key]["training_row"]) < 1e-12
    return dict(ticker=ticker, target_quarter=target, features_checked=cmp["checked"], features_mismatched=cmp["mismatched"], scores=scores,
                ok=not cmp["mismatched"] and all(v["identical"] for v in scores.values()))


def _write_cohort(root: Path, tickers, target):
    root.mkdir(parents=True, exist_ok=True)
    with (root / "cohort.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["ticker", "target_quarter", "y", "industry"])
        w.writeheader()
        w.writerows(dict(ticker=t, target_quarter=target, y=0, industry="") for t in tickers)


_SAVE_LOCK = threading.Lock()   # read-modify-write of forecast_scores.json
_FETCH_LOCK = threading.Lock()  # one MOPS download + scoring at a time: polite to MOPS and the downloader's sqlite file is single-writer


def save(export_dir: Path, records, target: str):
    f = export_dir / "forecast_scores.json"
    with _SAVE_LOCK:
        old = json.loads(f.read_text(encoding="utf-8")) if f.is_file() else dict(scores=[])
        keep = {(r["ticker"], r["target_quarter"]): r for r in old.get("scores", [])}
        for r in records:
            keep[(r["ticker"], r["target_quarter"])] = r
        doc = dict(version=em.MODEL_VERSION, generated_at=dt.datetime.now().isoformat(timespec="seconds"), index_basis=NOTE,
                   scores=sorted(keep.values(), key=lambda r: (r["target_quarter"], r["ticker"])))
        tmp = f.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, f)  # a reader never sees a half-written file
    return f


class LiveScoreError(RuntimeError):
    """MOPS could not be reached or the download failed. Nothing was stored, so a retry starts clean."""


def young_enough(row, max_age_hours: float, now=None):
    """`row` when its generated_at is less than max_age_hours old, else None."""
    try:
        made = dt.datetime.fromisoformat(row["generated_at"])
    except (ValueError, KeyError, TypeError):
        return None
    now = now or dt.datetime.now(tm.TZ)
    if made.tzinfo is None:
        made = made.replace(tzinfo=tm.TZ)
    return row if dt.timedelta(0) <= now - made < dt.timedelta(hours=max_age_hours) else None


class FileStore:
    """Forecast records in <export_dir>/forecast_scores.json. Any object with get(ticker, target) -> dict | None and
    put(record) can replace it (the web service uses Firestore, see scripts/forecast_store.py)."""

    def __init__(self, export_dir: Path):
        self.export_dir = Path(export_dir)

    def get(self, ticker: str, target: str):
        f = self.export_dir / "forecast_scores.json"
        if not f.is_file():
            return None
        try:
            rows = json.loads(f.read_text(encoding="utf-8")).get("scores", [])
            return next(r for r in rows if r.get("ticker") == ticker and r.get("target_quarter") == target)
        except (ValueError, StopIteration, OSError):
            return None

    def put(self, record: dict):
        save(self.export_dir, [record], record["target_quarter"])


def stored_record(export_dir: Path, ticker: str, target: str, max_age_hours: float = 24.0, now=None):
    """The stored forecast row of (ticker, target) when it was generated less than max_age_hours ago, else None."""
    row = FileStore(export_dir).get(ticker, target)
    return young_enough(row, max_age_hours, now) if row else None


def score_company(ticker: str, target: str, fresh: Path, export_dir: Path, *, max_age_hours: float = 24.0, delay: float = 2.0,
                  months: int = 24, on_stage=None, fetcher=None, store=None):
    """One company, on demand. Returns (record, from_store). on_stage(name) is called with 'cached' | 'fetching' | 'scoring' |
    'saving' so a caller can show real progress. The record is the same one the batch run writes; a stored record younger than
    max_age_hours is returned as it is, nothing is downloaded or scored again."""
    if not re.fullmatch(r"\d{4,6}", ticker or ""):
        raise ValueError("ticker must be 4-6 digits")
    if not TARGET.match(target):
        raise ValueError("target must look like 2027Q1")
    stage = on_stage or (lambda name: None)
    store = store or FileStore(export_dir)
    with _FETCH_LOCK:
        found = store.get(ticker, target)  # looked up inside the lock: a request that waited reuses its result
        row = young_enough(found, max_age_hours) if found else None
        if row is not None and ss.enabled() and row.get("eligible") and "semantic" not in row:
            row = None  # stored before the semantic layer existed: score it again so the page can show the announcements
        if row is not None:
            stage("cached")
            return row, True
        stage("fetching")
        try:
            (fetcher or fetch)(fresh, [ticker], target, months, delay)
        except Exception as exc:
            raise LiveScoreError(f"MOPS download failed for {ticker}: {exc}") from exc
        stage("scoring")
        rec, = score_live(fresh, export_dir, [ticker], target, dt.datetime.now(tm.TZ).date(), months)
        stage("saving")
        store.put(rec)
        return rec, False


def fetch(fresh: Path, tickers, target: str, months: int = 24, delay: float = 2.0):
    """MOPS announcement lists for the window of each company, through the same downloader the research data came from."""
    spec = importlib.util.spec_from_file_location("download_fresh", Path(__file__).resolve().parents[1] / "research" / "fresh_downloader" / "download_fresh.py")
    dl = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(dl)
    _write_cohort(fresh, tickers, target)
    c = dl.Client(fresh, delay)
    try:
        year = dt.datetime.now(tm.TZ).year
        for tk in tickers:  # the running year's list keeps growing: forget its status so it is downloaded again
            c.db.execute("DELETE FROM jobs WHERE key=? AND status IN ('parsed_unreconciled','explicit_empty','partial')", (f"mops:{tk}:{year}",))
        c.db.commit()
        dl.disclosures(c, [dict(ticker=t, target_quarter=target) for t in tickers], months, 0)
    finally:
        c.export_log()
        c.db.close()


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--fresh", required=True, help="folder with events/, details/, progress.sqlite3 (created by --fetch)")
    a.add_argument("--models", default="data/model_export")
    a.add_argument("--target", required=True)
    a.add_argument("--tickers", nargs="+", required=True)
    a.add_argument("--as-of", help="YYYY-MM-DD information cut-off, default today")
    a.add_argument("--fetch", action="store_true", help="download MOPS announcement lists first, then stop (run again without --fetch to score)")
    a.add_argument("--live", action="store_true", help="per ticker: reuse a stored record younger than --max-age-hours, else download, score and store")
    a.add_argument("--max-age-hours", type=float, default=24.0)
    a.add_argument("--delay", type=float, default=2.0)
    a.add_argument("--months", type=int, default=24)
    a.add_argument("--body-cap", type=int, default=15)
    a.add_argument("--financials")
    a.add_argument("--semantic", action="store_true", help="also store the semantic signals (needs: pip install fastembed; downloads the encoder once)")
    a.add_argument("--check-features", metavar="SAMPLES_FEATURES_CSV",
                   help="parity check of the first --tickers entry against a temporal_mining samples_features.csv, then stop")
    x = a.parse_args()
    if x.semantic:
        os.environ["FINTRUST_SEMANTIC"] = "1"
    if not TARGET.match(x.target):
        a.error("--target must look like 2027Q1")
    bad = [t for t in x.tickers if not (t.isdigit() and 4 <= len(t) <= 6)]
    if bad:
        a.error(f"invalid tickers: {bad}")
    if x.check_features:
        res = parity_check(Path(x.fresh), Path(x.models), x.tickers[0], x.target, Path(x.check_features), x.months, x.body_cap)
        print(json.dumps(res, ensure_ascii=False, indent=1, default=str))
        sys.exit(0 if res["ok"] else 1)
    if x.live:
        for tk in x.tickers:
            rec, stored = score_company(tk, x.target, Path(x.fresh), Path(x.models), max_age_hours=x.max_age_hours, delay=x.delay,
                                        months=x.months, on_stage=lambda n, tk=tk: print(f"{tk} {n}", flush=True))
            h = rec["headline"]
            print(f"{tk} {x.target} ({'stored' if stored else 'new'}): " + (f"headline {h['index']} {h['level']}" if h else f"no score: {rec['reason']}"))
        return
    if x.fetch:
        fetch(Path(x.fresh), x.tickers, x.target, x.months, x.delay)
        return
    as_of = dt.date.fromisoformat(x.as_of) if x.as_of else dt.datetime.now(tm.TZ).date()
    recs = score_live(Path(x.fresh), Path(x.models), x.tickers, x.target, as_of, x.months, x.body_cap, x.financials)
    path = save(Path(x.models), recs, x.target)
    for r in recs:
        h, c = r["headline"], r["content"]
        print(f"{r['ticker']} {r['target_quarter']} as_of {r['as_of']}{' (preliminary)' if r['preliminary'] else ''}: "
              + (f"headline {h['index']} {h['level']}" + (f", content {c['index']} {c['level']}" if c else "") if h
                 else "not scored - " + r["reason"]), file=sys.stderr)
    print(f"wrote {path}", file=sys.stderr)


if __name__ == "__main__":
    main()
