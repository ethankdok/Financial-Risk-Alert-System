"""Check a deployed web address end to end: model card, a stored forecast, and a real live query (download, score, store).

    python -m scripts.verify_forecast_deploy https://<web-url-or-tag-url> --stored 2330 --live 2327
Exit code 0 only when every check passed. --live needs the service to reach MOPS; a FAIL there with 503 "目前無法取得公告資料"
means the cloud cannot reach MOPS (or is blocked), which no code change fixes.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request


def http(method: str, url: str, timeout: float = 60.0):
    req = urllib.request.Request(url, method=method, headers={"Accept": "application/json", "User-Agent": "fintrust-deploy-check"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf-8") or "null")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8") or "null")
        except ValueError:
            return e.code, None


def run(base: str, stored: str | None, live: str | None, fetch=http, sleep=time.sleep, quarter: str | None = None, limit_s: float = 240.0,
        require_semantic: bool = False):
    base = base.rstrip("/")
    api = base + "/api/research/risk/"
    results = []

    def check(name, ok, detail=""):
        results.append((name, bool(ok)))
        print(("PASS " if ok else "FAIL ") + name + (f"  {detail}" if detail else ""))
        return bool(ok)

    st, body = fetch("GET", api + "model-card")
    check("model card", st == 200 and (body or {}).get("success") and "headline" in (body["data"].get("models") or {}), f"HTTP {st}")
    has_semantic = lambda r: len(((r or {}).get("semantic") or {}).get("axes") or []) == 8
    if stored:
        st, body = fetch("GET", api + "forecast/" + stored)
        rows = ((body or {}).get("data") or {}).get("scores") or []
        check(f"stored forecast {stored}", st == 200 and rows and rows[0].get("headline"), f"HTTP {st}, {len(rows)} rows")
        if require_semantic:  # the stored record was written with the semantic layer on (re-scored and re-seeded)
            check(f"stored forecast {stored} has semantic signals", bool(rows) and has_semantic(rows[0]))
    if live:
        q = quarter or _next_quarter()
        st, body = fetch("POST", f"{api}forecast/{live}/jobs?target_quarter={q}")
        if not check(f"live query {live} accepted", st == 200 and (body or {}).get("success"), f"HTTP {st} {json.dumps(body, ensure_ascii=False)[:160] if st != 200 else ''}"):
            return results
        job, stages, t0 = body["data"], [], time.monotonic()
        while job.get("status") in ("queued", "running") and time.monotonic() - t0 < limit_s:
            if not stages or stages[-1] != job.get("stage"):
                stages.append(job.get("stage"))
            sleep(1.5)
            st, body = fetch("GET", f"{api}forecast/jobs/{job['job_id']}")
            if st != 200:
                check(f"live query {live} polling", False, f"HTTP {st} {json.dumps(body, ensure_ascii=False)[:160]}")
                return results
            job = body["data"]
        rec = job.get("record") or {}
        done = job.get("status") == "completed"
        check(f"live query {live} finished", done, f"status={job.get('status')} message={job.get('message')} stages={stages} {time.monotonic() - t0:.0f}s")
        if done:
            check(f"live record {live}", rec.get("ticker") == live and rec.get("target_quarter") == q and rec.get("analysis_mode") == "prospective" and "eligible" in rec,
                  f"eligible={rec.get('eligible')} level={(rec.get('headline') or {}).get('level')}")
            if require_semantic and rec.get("eligible"):  # proves the encoder inside the Cloud Run image loaded and ran
                check(f"live record {live} has semantic signals", has_semantic(rec), f"semantic={'null' if rec.get('semantic') is None else 'missing' if 'semantic' not in rec else 'present'}")
            st, body = fetch("GET", api + "forecast/" + live)
            check(f"{live} readable afterwards (stored)", st == 200, f"HTTP {st}")
    return results


def _next_quarter():
    import datetime as dt
    now = dt.datetime.now(dt.timezone(dt.timedelta(hours=8)))
    n = now.year * 4 + (now.month - 1) // 3 + 1
    return f"{n // 4}Q{n % 4 + 1}"


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("base_url")
    a.add_argument("--stored", help="ticker that must already be stored, e.g. 2330")
    a.add_argument("--live", help="ticker to query live, a company that is not stored yet, e.g. 2327")
    a.add_argument("--require-semantic", action="store_true", help="also require the semantic signals in the stored and in the live record")
    x = a.parse_args()
    res = run(x.base_url, x.stored, x.live, require_semantic=x.require_semantic)
    sys.exit(0 if res and all(ok for _, ok in res) else 1)


if __name__ == "__main__":
    main()
