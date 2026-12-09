"""MOPS material-announcement BODY text (the 詳細資料 page behind each listing row).

The listing row already stored by download_fresh.py contains the button
    onclick="...action='ajax_t05st01';...seq_no.value='1';spoke_time.value='152843';spoke_date.value='20190108';
             co_id.value='1806';TYPEK.value='sii';..."
This tool reads those five values back out of `raw_row` and requests the detail page for them.

Why a per-sample cap: every sample gets the SAME rule (the --per-sample most recent in-window events before its cutoff),
so positives never get more body text than controls. ~2 s per request: 6,000 pages is roughly 3.5 hours; resumable.

    python research/fresh_downloader/fetch_details.py --probe 1806            # 1-4 requests, saves raw replies, prints verdict
    python research/fresh_downloader/fetch_details.py --per-sample 20 --max-jobs 300
"""
import argparse, hashlib, json, re, sys
from datetime import timedelta
from pathlib import Path
from bs4 import BeautifulSoup
from download_fresh import Client, MOPS, qstart, read_csv, dump, sha, clean, soup_of, CASES

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # fintrust_backend, for scripts.body_features
from scripts.body_features import classify, RISK

ONCLICK = {k: re.compile(k + r"\.value='([^']*)'") for k in ("seq_no", "spoke_time", "spoke_date", "co_id", "TYPEK")}
BUSY = ("access denied", "captcha", "查詢過於頻繁", "拒絕存取", "系統忙碌", "請稍後再試", "the page cannot be accessed")
BODY_MARK = ("主旨", "說明")


def row_identity(raw_row):
    """The five form values of a listing row, or None when the row has no 詳細資料 button."""
    out = {k: (m.search(raw_row).group(1) if m.search(raw_row) else "") for k, m in ONCLICK.items()}
    return out if all(out[k] for k in ("seq_no", "spoke_time", "spoke_date", "co_id")) else None


def detail_params(ident, step="2"):
    return {"encodeURIComponent": "1", "step": step, "firstin": "1", "off": "1", "TYPEK": ident.get("TYPEK") or "all",
            "co_id": ident["co_id"], "spoke_date": ident["spoke_date"], "spoke_time": ident["spoke_time"], "seq_no": ident["seq_no"]}


def parse_detail(raw, ident):
    """-> {'text': body}. Raises PermissionError on busy/blocked pages, ValueError when it is not a detail page."""
    soup = soup_of(raw)
    page = soup.get_text(" ", strip=True)
    if any(x in page.lower() for x in BUSY):
        raise PermissionError("source restriction / busy response")
    for tag in soup(["script", "style", "input", "button"]):
        tag.decompose()
    cells = []
    for tr in soup.find_all("tr"):
        c = [clean(x.get_text(" ", strip=True)) for x in tr.find_all(["th", "td"], recursive=False)]
        if c and any(any(m in x for m in BODY_MARK) for x in c):
            cells.append(" ".join(x for x in c if x))
    text = "\n".join(dict.fromkeys(cells)) or ""
    if not any(m in text for m in BODY_MARK) or len(text) < 20:
        raise ValueError("unrecognized detail page")
    if ident["co_id"] not in page:
        raise ValueError("detail page does not mention the requested company")
    return {"text": text}


def fetch_order(code):
    """Case companies first, then controls in a fixed pseudo-random order, so that stopping at any point leaves a
    uniform sample of controls over all industries instead of 'every company whose ticker starts with 1'."""
    return (0 if code in CASES else 1, hashlib.md5(code.encode()).hexdigest())


WINDOW_DAYS = round(24 * 30.4)


def sample_rows(s, root, skip_routine=False, window_days=WINDOW_DAYS, risk_only=False):
    """Listing rows (date+time, identity) of one sample inside its pre-cutoff window, newest first.
    risk_only keeps only rows whose 主旨 already names a risk topic (generic headlines such as 董事會決議事項 are dropped)."""
    cutoff = qstart(s["target_quarter"]) - timedelta(days=1)
    lo = cutoff - timedelta(days=window_days)
    rows = []
    for f in sorted((root / "events" / s["ticker"]).glob("*.json")):
        for r in json.loads(f.read_text(encoding="utf-8")):
            ident = row_identity(r.get("raw_row", ""))
            if not ident:
                continue
            d = f"{ident['spoke_date'][:4]}-{ident['spoke_date'][4:6]}-{ident['spoke_date'][6:]}"
            if lo.isoformat() <= d <= cutoff.isoformat():
                if skip_routine and classify(r.get("title", ""), "")[1]:
                    continue
                if risk_only and not any(k in RISK for k in classify(r.get("title", ""), "")[0]):
                    continue
                rows.append((d + ident["spoke_time"], ident))
    return sorted(rows, key=lambda x: x[0], reverse=True)


def choose_controls(cohort, root, k, skip_routine=False, window_days=WINDOW_DAYS, risk_only=False, caps=None):
    """Matched subset: every case + the first k controls of its industry in fetch_order (companies whose bodies are already on disk first, then a fixed pseudo-random order
    by ticker hash, so the choice is reproducible and independent of the label). Controls with no usable listing rows
    (no MOPS record / not a public issuer / no events in the window) do not take a slot. k=0 keeps everyone."""
    caps = caps or {}
    if not k and not caps:
        return list(cohort)
    keep = [s for s in cohort if s.get("y") in (1, "1") or s["ticker"] in CASES]
    industries = {s.get("industry") for s in keep}
    taken = {i: 0 for i in industries}
    def fetched(s):  # details already on disk: reuse them first (which companies got fetched earlier was set by the hash order)
        return any((root / "details" / s["ticker"]).glob("*.json"))

    for s in sorted((s for s in cohort if s not in keep), key=lambda s: (not fetched(s), fetch_order(s["ticker"]))):
        i = s.get("industry")
        limit = caps.get(i, k)  # 0 = every control of that industry
        if i in taken and (not limit or taken[i] < limit) and sample_rows(s, root, skip_routine, window_days, risk_only):
            keep.append(s)
            taken[i] += 1
    return keep


def pick(cohort, root, per_sample, skip_routine=False, controls_per_case=0, window_days=WINDOW_DAYS, risk_only=False, caps=None):
    """Same rule for every sample: the latest in-window listing rows on/before cutoff (per_sample=0: all of them).
    With skip_routine, rows whose 主旨 is a routine template (shareholder-meeting notice, monthly liquidity template,
    investor call, dividend resolution, committee roster) are left out; generic headlines are always kept.
    With controls_per_case=k, only the cases and k controls per case industry are kept (see choose_controls).
    Dedup across samples."""
    want = {}
    for s in choose_controls(cohort, root, controls_per_case, skip_routine, window_days, risk_only, caps):
        for _, ident in sample_rows(s, root, skip_routine, window_days, risk_only)[: (per_sample or None)]:
            want[(ident["co_id"], ident["spoke_date"], ident["spoke_time"], ident["seq_no"])] = ident
    return want


def fetch_one(c, ident, step):
    raw, url = c.fetch(MOPS, detail_params(ident, step), limit=5_000_000)
    return raw, url, parse_detail(raw, ident)


def probe(c, root, code):
    f = next(iter(sorted((root / "events" / code).glob("*.json"))), None)
    ident = next((row_identity(r.get("raw_row", "")) for r in json.loads(f.read_text(encoding="utf-8"))
                  if row_identity(r.get("raw_row", ""))), None) if f else None
    if not ident:
        raise SystemExit(f"no listing row with a 詳細資料 button under events/{code}/")
    print("trying row", ident)
    for step in ("2", "1"):
        raw, url = c.fetch(MOPS, detail_params(ident, step), limit=5_000_000)
        arch = c.archive("mops_detail_probe", raw, ".html")
        try:
            body = parse_detail(raw, ident)["text"]
            print(f"step={step}: OK ({len(body)} chars) saved {arch}\n---\n{body[:500]}")
            return step
        except (ValueError, PermissionError) as e:
            print(f"step={step}: {e}; saved {arch}; page text starts: {clean(soup_of(raw).get_text(' ', strip=True))[:200]}")
    print("No candidate worked. Send me the saved .html path above; do not retry in a loop.")


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--out", default="fintrust_fresh")
    a.add_argument("--probe", metavar="CODE")
    a.add_argument("--step", default="2", help="detail request step value (use the one --probe reported OK)")
    a.add_argument("--per-sample", type=int, default=20, help="0 = every in-window event")
    a.add_argument("--non-routine", action="store_true", help="skip routine-template announcements (see body_features.ROUTINE)")
    a.add_argument("--controls-per-case", type=int, default=0, metavar="K",
                   help="keep only the cases and K same-industry controls per case (fixed hash order); 0 = all controls")
    a.add_argument("--industry-cap", action="append", default=[], metavar="CODE=K",
                   help="per-industry control cap overriding --controls-per-case, e.g. 22=4 (0 = all); repeatable")
    a.add_argument("--window-days", type=int, default=WINDOW_DAYS, help="days before the cutoff to fetch (body features use at most 365)")
    a.add_argument("--risk-title-only", action="store_true", help="only rows whose 主旨 names a risk topic; generic headlines are skipped")
    a.add_argument("--max-jobs", type=int, default=0)
    a.add_argument("--delay", type=float, default=2)
    x = a.parse_args()
    if x.delay < 1 or x.per_sample < 0 or x.max_jobs < 0 or x.controls_per_case < 0 or x.window_days < 1:
        a.error("invalid bounds")
    root = Path(x.out)
    c = Client(root, x.delay)
    try:
        if x.probe:
            probe(c, root, x.probe)
            return
        caps = {k: int(v) for k, v in (item.split("=") for item in x.industry_cap)}
        cohort = read_csv(root / "cohort.csv")
        chosen = choose_controls(cohort, root, x.controls_per_case, x.non_routine, x.window_days, x.risk_title_only, caps)
        # Companies this run targets (each has at least one candidate announcement): the body analysis is restricted to exactly these.
        (root / "details_subset.json").write_text(json.dumps(sorted({s["ticker"] for s in chosen})), encoding="utf-8")
        want = pick(cohort, root, x.per_sample, x.non_routine, x.controls_per_case, x.window_days, x.risk_title_only, caps)
        print("detail pages planned", len(want), flush=True)
        n = 0
        for (code, d, t, seq), ident in sorted(sorted(want.items(), key=lambda kv: (kv[0][1] + kv[0][2], kv[0][3]), reverse=True),
                                                key=lambda kv: fetch_order(kv[0][0])):  # stable: newest first inside a company
            key = f"detail:{code}:{d}:{t}:{seq}"
            dest = root / "details" / code / f"{d}{t}_{seq}.json"
            if dest.exists():
                continue
            if x.max_jobs and n >= x.max_jobs:
                break
            n += 1
            try:
                raw, url, body = fetch_one(c, ident, x.step)
                dump(dest, dict(ticker=code, spoke_date=d, spoke_time=t, seq_no=seq, text=body["text"], source="MOPS",
                                text_scope="detail_body", source_url=url, archive=c.archive("mops_detail", raw, ".html"), sha256=sha(raw)))
                c.record(key, "detail_ok", count=len(body["text"]))
            except PermissionError as e:
                c.record(key, "blocked", error=str(e))
                break
            except Exception as e:
                c.record(key, "failed", error=str(e)[:300])
    finally:
        c.export_log()
        c.db.close()


if __name__ == "__main__":
    main()
