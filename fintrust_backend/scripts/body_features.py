"""Body-text features for MOPS announcements (主旨 + 說明), as-of a cutoff.

Built from the real page layout seen in fetch_details output: a 主旨 line, then numbered fields such as
"1.事實發生日:109/08/12 2.公司名稱:… 5.發生緣由:…", and for many templates a "(單位:仟元):226,242" amount.

Everything here is a deterministic function of events published on or before the cutoff. Nothing is fitted, so there
is nothing to leak across validation folds; per-fold scaling happens later in temporal_mining.evaluate.

Feature families (all prefixed bd_ and computed over 30/90/180/365-day windows):
  * event-type counts (rule taxonomy on 主旨 + the start of 說明) and the share of non-routine events
  * amounts and percentages extracted from the body (NT$ thousand, log10) and related-party / counterparty flags
  * body lexicon tone (negative / uncertainty / litigious / governance-stress words), computed only where a body exists
  * cross-period drift: cosine and JSD between the recent and the previous period's text (character bigrams)
Coverage columns (bd_w*_body_share) say how many events had a body, because bodies are fetched in stages.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from datetime import timedelta

import numpy as np

from app.services import temporal_text_features as t

# First hit decides "routine"; every hit counts as a topic. Patterns are applied to 主旨 + first 500 chars of 說明.
ROUTINE = {
    "routine_meeting": r"股東(?:常|臨時)?會|停止過戶|召集事由",
    "routine_liquidity": r"自結財務|高流動性資產",
    "routine_investor_call": r"法人說明會|法說會",
    "routine_dividend": r"股利分派|配息|除息|除權|現金股利|盈餘分配|股東配發",
    "routine_committee": r"薪資報酬委員會|審計委員會.*(?:委員|成員)",
}
RISK = {
    "auditor_change": r"會計師.*(?:異動|更換|變更|辭)|簽證會計師|更換.*會計師",
    "director_change": r"(?:董事|監察人|獨立董事).{0,12}(?:辭|解任|改選|補選|異動|變動|全面改選|當然解任)",
    "officer_change": r"(?:董事長|總經理|財務長|會計主管|發言人|稽核主管|內部稽核|公司治理主管|財務主管).{0,10}(?:異動|辭|解任|任命|新任|就任|變動|離職)",
    "endorsement_guarantee": r"背書保證",
    "loan_to_others": r"資金貸與",
    "related_party": r"關係人|關係企業|利害關係",
    "private_placement": r"私募",
    "debt_financing": r"公司債|可轉換|借款|聯貸|融資|授信",
    "asset_transaction": r"(?:取得|處分|出售|購買|買入|賣出).{0,12}(?:不動產|土地|廠房|股權|股票|有價證券|資產)|併購|收購|合併|股份轉換|分割|轉投資",
    "litigation_regulatory": r"訴訟|起訴|檢調|搜索|法院|裁罰|違反|調查|約談|偵查|羈押|金管會|證券交易所.{0,10}(?:函|注意|處置)|警示|變更交易",
    "filing_correction": r"更正|重編|補正|重大差異|修正.{0,6}財務",
    "impairment_loss": r"減損|虧損|呆帳|備抵|信用損失|跌價損失",
    "capital_change": r"減資|增資|庫藏股|資本額|資本公積.*彌補",
    "pledge": r"質押|設質|解質",
    "going_concern_stress": r"繼續經營|淨值.{0,8}(?:低於|不足)|財務困難|重整|停工|解散|清算|停止營業|倒閉|跳票",
    "major_contract": r"合約|契約|訂單|合作備忘|簽訂|簽署",
    "clarification": r"澄清|媒體報導|報導.{0,6}(?:說明|回應)",
    "insider_holding": r"內部人|持股轉讓|申報轉讓|持股異動|股權異動",
    "earnings_report": r"營業收入|營收|盈餘|綜合損益|獲利|合併財務報告|財務報告",
}
CATEGORIES = list(ROUTINE) + list(RISK)
_RX = {k: re.compile(v) for k, v in {**ROUTINE, **RISK}.items()}

# Announcement-language stress words, added to the generic lexicon in temporal_text_features. Provisional and
# unvalidated: they exist so tone can be computed on bodies; a pretrained model is compared against this later.
STRESS = ("辭任", "解任", "終止", "撤銷", "不予", "逾期", "異常", "未能", "延遲", "補正", "更正", "違反", "疑似",
          "無法", "催收", "遲延", "短絀", "不足", "撤回", "駁回", "賠償", "查封", "凍結", "扣押", "遭", "糾紛")

_AMOUNT = re.compile(r"(?:新台幣|新臺幣|NT\$|NTD)?\s*([\d,]+(?:\.\d+)?)\s*(億|萬|仟元|千元|元)")
_UNIT_FIELD = re.compile(r"\(單位[:：]?\s*(仟元|千元|元|萬元)\)\s*[:：]\s*(-?[\d,]+(?:\.\d+)?)")
_PCT = re.compile(r"([\d]+(?:\.\d+)?)\s*%")
_REL_YES = re.compile(r"(?:是否為關係人|與公司關係|交易對象.{0,6}關係)[^\n:：]{0,10}[:：]\s*(?:是|關係人|子公司|母公司|關聯)")
_CPTY = re.compile(r"(?:交易(?:相對人|對象)|貸與對象|背書保證對象|對象)[:：]\s*([^\s\d:：]{2,24})")


def split_body(text):
    """主旨 and 說明 from the stored detail text ('主旨 … 說明 …'); empty strings if no body."""
    s = t.normalized(text)
    if not s:
        return "", ""
    m = re.match(r"^主旨\s*(.*?)\s*說明\s*(.*)$", s)
    return (m.group(1), m.group(2)) if m else (s, "")


def classify(title, body):
    """Return (topics, is_routine). Multi-label.

    A routine template in the 主旨 decides on its own: the liquidity template quotes 短期借款, and a dividend
    resolution quotes 增資, which must not turn them into financing or capital events. For a generic 主旨 such as
    '董事會決議事項' the start of the body decides, and a dividend-linked capital increase stays routine."""
    title = t.normalized(title)
    in_title = [k for k, rx in _RX.items() if rx.search(title)]
    if any(k in ROUTINE for k in in_title) and not any(k in RISK and k not in ("earnings_report", "capital_change") for k in in_title):
        return [k for k in in_title if k in ROUTINE], True
    hits = [k for k, rx in _RX.items() if rx.search(f"{title} {body[:500]}")]
    risky = [k for k in hits if k in RISK]
    if "routine_dividend" in hits and set(risky) <= {"capital_change", "earnings_report"}:
        return hits, True
    return hits, bool(hits) and not risky


def amounts_kntd(body):
    """All NT$ amounts found, in NT$ thousand."""
    out = []
    body = t.normalized(body)  # full-width brackets/digits become ASCII, as in split_body
    mult = {"億": 100000.0, "萬": 10.0, "萬元": 10.0, "仟元": 1.0, "千元": 1.0, "元": 0.001}
    for u, v in _UNIT_FIELD.findall(body):
        try:
            out.append(float(v.replace(",", "")) * mult[u])
        except ValueError:
            pass
    for v, u in _AMOUNT.findall(body):
        try:
            out.append(float(v.replace(",", "")) * mult[u])
        except ValueError:
            pass
    return [a for a in out if a > 0]


def tone(body):
    n = max(len(body), 1)
    per100 = 100.0 / n
    return dict(neg=(t.hits(body, t.NEGATIVE) + t.hits(body, STRESS)) * per100,
                unc=t.hits(body, t.UNCERTAINTY) * per100, lit=t.hits(body, t.LITIGIOUS) * per100)


def _doc(e, body=None):
    if body is None:
        body = split_body(_body_text(e))[1]
    raw = f"{t.normalized(e['title'])} {body}"
    return re.sub(r"\d+", "0", raw)


def _grams(text, n=2):
    s = re.sub(r"\s+", "", text)
    return Counter(s[i:i + n] for i in range(len(s) - n + 1))


def cosine_jsd(a, b, min_chars=150):
    """Cosine similarity and Jensen-Shannon divergence (base 2) of two documents' character-bigram distributions."""
    ca, cb = _grams(a), _grams(b)
    if sum(ca.values()) < min_chars or sum(cb.values()) < min_chars:
        return np.nan, np.nan
    keys = set(ca) | set(cb)
    va = np.array([ca[k] for k in keys], float)
    vb = np.array([cb[k] for k in keys], float)
    cos = float(va @ vb / (np.linalg.norm(va) * np.linalg.norm(vb)))
    pa, pb = va / va.sum(), vb / vb.sum()
    m = (pa + pb) / 2
    kl = lambda p, q: float(np.sum(p[p > 0] * np.log2(p[p > 0] / q[p > 0])))
    return cos, 0.5 * kl(pa, m) + 0.5 * kl(pb, m)


def _empty():
    cols = {}
    for d in (30, 90, 180, 365):
        cols[f"bd_w{d}_nonroutine"] = 0
        cols[f"bd_w{d}_nonroutine_share"] = np.nan
        cols[f"bd_w{d}_body_share"] = np.nan
        for k in CATEGORIES:
            cols[f"bd_w{d}_cat_{k}"] = 0
        for k in ("neg", "unc", "lit"):
            cols[f"bd_w{d}_tone_{k}"] = np.nan
        cols[f"bd_w{d}_amount_log10_max"] = np.nan
        cols[f"bd_w{d}_n_amounts"] = 0
        cols[f"bd_w{d}_pct_max"] = np.nan
        cols[f"bd_w{d}_related_flag"] = 0
        cols[f"bd_w{d}_counterparties"] = 0
    for r in (90, 180):
        cols[f"bd_drift_cos_{r}"] = np.nan
        cols[f"bd_drift_jsd_{r}"] = np.nan
    cols["bd_nonroutine_burst_90"] = np.nan
    cols["bd_n_bodies"] = 0
    return cols


MIN_BODY_CHARS = 60


def _body_text(e):
    """Body kept separately (e['body_text']) so the headline pipeline never sees it; falls back to e['text']."""
    return e.get("body_text") if e.get("body_text") is not None else (e.get("text") or "")


def select_bodies(events, cutoff, cap, days=365, risk_title_only=True, min_chars=MIN_BODY_CHARS):
    """ids of the events whose body may be used: the SAME rule for every company, so cases never get more text.
    Within `days` before the cutoff, only bodies of at least `min_chars` characters (shorter ones are template stubs),
    only titles that name a risk topic (what fetch_details --risk-title-only downloaded), identical bodies published the
    same day counted once, newest `cap` first."""
    cut = cutoff.astimezone(t.TZ)
    seen, keep = set(), []
    for e in sorted(events, key=lambda e: t.timestamp(e), reverse=True):
        ts = t.timestamp(e)
        body = _body_text(e)
        if ts > cut or ts <= cut - timedelta(days=days) or len(body) < min_chars:
            continue
        if risk_title_only and not any(k in RISK for k in classify(e["title"], "")[0]):
            continue
        key = (ts.date(), re.sub(r"\s+", "", body))
        if key in seen:
            continue
        seen.add(key)
        keep.append(e["id"] if "id" in e else id(e))
        if cap and len(keep) >= cap:
            break
    return set(keep)


def body_columns():
    return list(_empty())


def body_asof(events, cutoff, cap=None, risk_title_only=True):
    """Features from `events` (already limited to published_at <= cutoff by the caller's window).
    cap=None uses every body present; cap=N applies select_bodies (same rule for every company)."""
    out = _empty()
    cut = cutoff.astimezone(t.TZ)
    usable = select_bodies(events, cutoff, cap, risk_title_only=risk_title_only) if cap else None
    out["bd_n_bodies"] = len(usable) if usable is not None else sum(bool(_body_text(e)) for e in events)
    info = []
    for e in events:
        ts = t.timestamp(e)
        if ts > cut:
            continue
        raw = _body_text(e) if usable is None or e.get("id", id(e)) in usable else ""
        _, body = split_body(raw)
        topics, routine = classify(e["title"], body)
        info.append((ts, e, body, topics, routine))
    for d in (30, 90, 180, 365):
        lo = cut - timedelta(days=d)
        w = [x for x in info if x[0] > lo]
        if not w:
            continue
        nr = [x for x in w if not x[4]]
        out[f"bd_w{d}_nonroutine"] = len(nr)
        out[f"bd_w{d}_nonroutine_share"] = len(nr) / len(w)
        withbody = [x for x in w if x[2]]
        out[f"bd_w{d}_body_share"] = len(withbody) / len(w)
        c = Counter(k for x in w for k in x[3])
        for k in CATEGORIES:
            out[f"bd_w{d}_cat_{k}"] = c[k]
        if withbody:
            tt = [tone(x[2]) for x in withbody]
            for k in ("neg", "unc", "lit"):
                out[f"bd_w{d}_tone_{k}"] = float(np.mean([z[k] for z in tt]))
            amts = [a for x in withbody for a in amounts_kntd(x[2])]
            out[f"bd_w{d}_n_amounts"] = len(amts)
            if amts:
                out[f"bd_w{d}_amount_log10_max"] = math.log10(max(amts))
            pcts = [float(v) for x in withbody for v in _PCT.findall(x[2]) if float(v) <= 1000]
            if pcts:
                out[f"bd_w{d}_pct_max"] = max(pcts)
            out[f"bd_w{d}_related_flag"] = sum(bool(_REL_YES.search(x[2])) for x in withbody)
            out[f"bd_w{d}_counterparties"] = len({m for x in withbody for m in _CPTY.findall(x[2])})
    for r in (90, 180):
        recent = [x for x in info if cut - timedelta(days=r) < x[0] <= cut]
        prior = [x for x in info if cut - timedelta(days=2 * r) < x[0] <= cut - timedelta(days=r)]
        cos, jsd = cosine_jsd(" ".join(_doc(x[1], x[2]) for x in recent), " ".join(_doc(x[1], x[2]) for x in prior))
        out[f"bd_drift_cos_{r}"], out[f"bd_drift_jsd_{r}"] = cos, jsd
    n90, n365 = out["bd_w90_nonroutine"], out["bd_w365_nonroutine"]
    out["bd_nonroutine_burst_90"] = n90 / ((n365 - n90) / 3.0 + 0.5)  # last quarter vs the average of the 3 before it
    return out
