"""Prepare reproducible, provenance-traceable financial fact-check annotation candidates.

CLI is offline: three original Cofacts CSV or CSV.ZIP tables + join table.
Cofacts reply labels are candidate review hints ONLY, never training ground truth.
A separate dual-review reconciliation promotes only independently agreed labels.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import heapq
import json
import re
import zipfile
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Mapping

SCHEMA = "fintrust-news-annotation-v1.0"
FINANCE = re.compile(r"投資|股票|股市|股價|台股|財報|營收|獲利|匯款|轉帳|虛擬貨幣|加密貨幣|理財|股利|上市|上櫃|證券|金管會|飆股|保證獲利|內線消息|股東|存股|基金|ETF|期貨|詐騙|投顧|群組帶單|央行|銀行|利率|債券")
FRAUD = re.compile(r"投資群組|飆股|保證獲利|穩賺|加LINE|加賴|入金|帶單|跟單|詐騙|資金盤|內線|假投資|一夜致富")
CANDIDATE_FIELDS = [
    "sample_id", "document_id", "source", "source_url", "article_id", "article_created_at",
    "original_text", "content_sha256", "source_reply_type", "source_reply_ids",
    "source_reference_urls", "source_conflict", "has_external_reference", "suggested_review_bucket",
    "review_priority", "review_state", "investment_inducement", "unverified_claim_cues",
    "factcheck_verdict", "label_source", "reviewer_count", "attribution"
]
TRAIN_FIELDS = ["document_id", "text", "investment_inducement", "unverified_claim_cues",
                "label_source", "sample_id", "source_url", "source_reply_type", "factcheck_verdict",
                "content_sha256", "annotation_version"]
REVIEW_FIELDS = ["sample_id", "reviewer_id", "investment_inducement", "unverified_claim_cues",
                 "factcheck_verdict", "factcheck_reference_url", "review_notes"]
ATTRIBUTION = "本編輯資料取自「Cofacts 真的假的」訊息回報機器人與查證協作社群，採 CC BY-SA 4.0 授權提供。"

@contextmanager
def open_csv(path: Path) -> Iterator[Iterator[dict[str, str]]]:
    """Read the public export as CSV/zip, preserving quoted multiline text."""
    if path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as archive:
            names = [x for x in archive.namelist() if x.lower().endswith(".csv") and not x.startswith("__MACOSX")]
            if len(names) != 1:
                raise ValueError(f"{path}: expected exactly one CSV member, found {len(names)}")
            import io
            with archive.open(names[0]) as stream:
                with io.TextIOWrapper(stream, encoding="utf-8-sig", newline="") as text_stream:
                    yield csv.DictReader(text_stream)
    else:
        with path.open(encoding="utf-8-sig", newline="") as f:
            yield csv.DictReader(f)

def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()

def file_hash(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as inp:
        for chunk in iter(lambda: inp.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

def normalized(text: str) -> str:
    return re.sub(r"\s+", "", text).casefold()

def write_csv(path: Path, headers: list[str], data: list[Mapping]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=headers, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(data)

def make_queue(articles: Path, links: Path, replies: Path, output: Path, *,
               limit: int = 1200, pool_multiplier: int = 15) -> dict:
    """Choose deterministic high-recall financial articles and join public replies.

    source_reply_type is never interpreted as a final truth or language label.
    """
    if limit < 1 or pool_multiplier < 2:
        raise ValueError("limit must be positive and pool multiplier >= 2")
    for path in (articles, links, replies):
        if not path.is_file():
            raise FileNotFoundError(path)
    pool_max = max(100, limit * pool_multiplier)
    heap: list[tuple[int, str, dict]] = []
    counters: Counter = Counter()
    with open_csv(articles) as rows:
        for article in rows:
            counters["articles_seen"] += 1
            text = (article.get("text") or "").strip()
            if article.get("articleType") != "TEXT" or article.get("status") != "NORMAL":
                continue
            if not (25 <= len(text) <= 20000) or not FINANCE.search(text):
                continue
            aid = (article.get("id") or "").strip()
            if not aid:
                continue
            key = digest(normalized(text))
            score = int(digest(aid + "\x00" + key)[:15], 16)
            entry = (-score, aid, {"article_id": aid, "text": text, "created_at": article.get("createdAt", ""), "group": key})
            if len(heap) < pool_max:
                heapq.heappush(heap, entry)
            elif -score > heap[0][0]:
                heapq.heapreplace(heap, entry)
            counters["financial_candidates"] += 1
    candidates = {r["article_id"]: r for _, _, r in heap}
    joined: dict[str, list[dict]] = defaultdict(list)
    requested_reply_ids = set()
    with open_csv(links) as rows:
        for link in rows:
            aid = link.get("articleId")
            if aid not in candidates or link.get("status") != "NORMAL":
                continue
            reply_id = (link.get("replyId") or "").strip()
            reply_type = (link.get("replyType") or "").strip()
            if not reply_id or reply_type not in {"RUMOR", "NOT_RUMOR", "OPINIONATED", "NOT_ARTICLE"}:
                continue
            joined[aid].append({"id": reply_id, "type": reply_type,
                                "positive": int(link.get("positiveFeedbackCount") or 0),
                                "negative": int(link.get("negativeFeedbackCount") or 0)})
            requested_reply_ids.add(reply_id)
    reply_docs = {}
    with open_csv(replies) as rows:
        for reply in rows:
            rid = reply.get("id")
            if rid not in requested_reply_ids:
                continue
            reply_docs[rid] = reply
    queues, seen_groups = [], set()
    for article in candidates.values():
        group = article["group"]
        if group in seen_groups:
            counters["duplicate_text"] += 1
            continue
        seen_groups.add(group)
        associated = joined.get(article["article_id"], [])
        votes = []
        refs = []
        retained = []
        for match in associated:
            reply = reply_docs.get(match["id"])
            if not reply:
                continue
            actual_type = (reply.get("type") or "").strip()
            if actual_type != match["type"]:
                counters["reply_type_mismatch"] += 1
                continue
            if actual_type in ("RUMOR", "NOT_RUMOR"):
                votes.append(actual_type)
                ref = (reply.get("reference") or "").strip()
                if ref:
                    refs.append(ref[:600])
            retained.append(match["id"])
        conflicting = "RUMOR" in votes and "NOT_RUMOR" in votes
        if conflicting:
            source_type = "CONFLICTING_REPLIES"
        elif len(set(votes)) == 1:
            source_type = votes[0]
        else:
            source_type = "UNCLASSIFIED"
        if conflicting:
            bucket = "conflicting"
        elif not refs:
            bucket = "unreferenced"
        elif source_type == "RUMOR":
            bucket = "rumor_review"
        elif source_type == "NOT_RUMOR":
            bucket = "nonrumor_review"
        else:
            bucket = "unclassified"
        priority = (100 if conflicting else 50 if FRAUD.search(article["text"]) else 25 if bucket=="unreferenced" else 10)
        rows = {
            "sample_id": "cf-" + digest(article["article_id"])[:16],
            "document_id": "cofacts-" + group[:24],
            "source": "Cofacts/line-msg-fact-check-tw",
            "source_url": "https://cofacts.tw/article/" + article["article_id"],
            "article_id": article["article_id"],
            "article_created_at": article["created_at"],
            "original_text": article["text"],
            "content_sha256": group,
            "source_reply_type": source_type,
            "source_reply_ids": "|".join(sorted(set(retained))),
            "source_reference_urls": " | ".join(refs[:4]),
            "source_conflict": "1" if conflicting else "0",
            "has_external_reference": "1" if refs else "0",
            "suggested_review_bucket": bucket,
            "review_priority": priority,
            "review_state": "PENDING_DUAL_REVIEW",
            # A candidate never receives human_verified / 0 / 1 labels automatically.
            "investment_inducement": "",
            "unverified_claim_cues": "",
            "factcheck_verdict": "",
            "label_source": "source_hint_only",
            "reviewer_count": "0",
            "attribution": ATTRIBUTION,
        }
        queues.append(rows)
        counters["bucket_"+bucket] += 1
    # Preserve representation across Cofacts reply types, prioritizing contradictory cases.
    buckets: dict[str, list[dict]] = defaultdict(list)
    for row in queues:
        buckets[row["suggested_review_bucket"]].append(row)
    for group in buckets.values():
        group.sort(key=lambda r:(-int(r["review_priority"]), digest(r["article_id"])))
    picks: list[dict] = []
    order = ("conflicting", "rumor_review", "nonrumor_review", "unreferenced", "unclassified")
    while len(picks) < limit and any(buckets.values()):
        changed = False
        for name in order:
            group = buckets[name]
            if group and len(picks)<limit:
                picks.append(group.pop(0))
                changed=True
        if not changed:
            break
    write_csv(output, CANDIDATE_FIELDS, picks)
    # Language-label reviewers get a blind text-only packet; source hints and prior
    # fact-check votes are withheld until the separate evidence-adjudication stage.
    blind = output.with_name(output.stem + "_blind.csv")
    write_csv(blind, ["sample_id", "document_id", "original_text", "article_created_at"],
              picks)
    manifest = {
        "schema": SCHEMA, "generated_at": datetime.now(timezone.utc).isoformat(),
        "input_sha256": {p.name: file_hash(p) for p in (articles, links, replies)},
        "selection": {"finance_regex": FINANCE.pattern, "max_candidates": limit,
                      "pool_multiplier": pool_multiplier, "method": "stable_hash_pool_then_bucket_round_robin",
                      "deduplication": "normalized_whitespace_content_sha256"},
        "output_count": len(picks), "output_sha256": file_hash(output),
        "blind_review_queue": blind.name, "blind_review_sha256": file_hash(blind),
        "review_buckets": dict(Counter(row["suggested_review_bucket"] for row in picks)),
        "source": "https://huggingface.co/datasets/Cofacts/line-msg-fact-check-tw",
        "license": "CC BY-SA 4.0 / Cofacts Data User Agreement",
        "label_policy": "All source labels are unverified candidate hints. No labels are exported for ML.",
        "attribution": ATTRIBUTION,
        "stats": dict(counters),
    }
    output.with_suffix(".manifest.json").write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    return manifest

def _v(value: str) -> str:
    return (value or "").strip().lower()

def reviewer_agreement(votes: Mapping[str, dict]) -> dict:
    """Two-annotator observed agreement and Cohen's kappa by language label."""
    pairs = [list(by_reviewer.values()) for by_reviewer in votes.values() if len(by_reviewer) == 2]
    stats = {}
    for column in ("investment_inducement", "unverified_claim_cues"):
        pairs_values = [(_v(rows[0][column]), _v(rows[1][column])) for rows in pairs]
        n = len(pairs_values)
        if n == 0:
            stats[column] = {"pair_count": 0, "agreement": None, "cohens_kappa": None}
            continue
        observed = sum(a == b for a,b in pairs_values)/n
        p1 = sum(a=="1" for a,_ in pairs_values)/n
        p2 = sum(b=="1" for _,b in pairs_values)/n
        expected = p1*p2 + (1-p1)*(1-p2)
        kappa = (observed-expected)/(1-expected) if expected < 1 else None
        stats[column] = {
            "pair_count": n,
            "agreement": round(observed,4),
            "cohens_kappa": round(kappa,4) if kappa is not None else None,
            "positive_rate_annotator_1": round(p1,4),
            "positive_rate_annotator_2": round(p2,4),
        }
    return stats

def reconcile(queue_path: Path, reviews_path: Path, output_path: Path, unresolved_path: Path) -> dict:
    """Two independent human reviewers must agree before promotion to training Y.

    No source "rumor" reply may be used as a truth/falsehood label.
    Falsehood categories are retained separately for evaluation and not
    silently converted to a binary supervised ML task.
    """
    with open_csv(queue_path) as rows:
        originals = {r["sample_id"]: r for r in rows if r.get("sample_id")}
    votes = defaultdict(dict)
    with open_csv(reviews_path) as rows:
        for i, row in enumerate(rows, 2):
            sid = row.get("sample_id", "")
            reviewer = row.get("reviewer_id", "").strip()
            if sid not in originals:
                raise ValueError(f"Review row {i}: unknown sample_id")
            if not reviewer or reviewer in votes[sid]:
                raise ValueError(f"Review row {i}: reviewer missing or duplicated")
            for col in ("investment_inducement", "unverified_claim_cues"):
                if _v(row.get(col, "")) not in ("0", "1"):
                    raise ValueError(f"Review row {i}: {col} must be 0 or 1")
            verdict = _v(row.get("factcheck_verdict", ""))
            if verdict not in ("", "true", "false", "partly_false", "insufficient", "clarification", "not_checked"):
                raise ValueError(f"Review row {i}: invalid factcheck verdict")
            if verdict in ("true", "false", "partly_false") and not (row.get("factcheck_reference_url") or "").strip().startswith("https://"):
                raise ValueError(f"Review row {i}: an https fact-check reference is required")
            votes[sid][reviewer] = row
    accepted, unresolved = [], []
    for sid, record in sorted(originals.items()):
        rows = list(votes[sid].values())
        if len(rows) != 2:
            unresolved.append({"sample_id": sid, "reason": "needs_two_reviewers", "reviewer_count": len(rows)})
            continue
        first, second = rows
        disagreement = [k for k in ("investment_inducement","unverified_claim_cues") if _v(first[k]) != _v(second[k])]
        # We do not force matching source-verdict interpretation: preserve unknown as unknown.
        first_verdict, second_verdict = _v(first.get("factcheck_verdict", "")), _v(second.get("factcheck_verdict", ""))
        if first_verdict != second_verdict:
            disagreement.append("factcheck_verdict")
        if disagreement:
            unresolved.append({"sample_id": sid, "reason": "disagreement:"+",".join(disagreement), "reviewer_count": 2})
            continue
        accepted.append({
            "document_id": record["document_id"], "text": record["original_text"],
            "investment_inducement": first["investment_inducement"],
            "unverified_claim_cues": first["unverified_claim_cues"],
            "label_source": "human_verified",
            "sample_id": sid, "source_url": record["source_url"],
            "source_reply_type": record["source_reply_type"],
            "factcheck_verdict": first_verdict or "not_checked",
            "content_sha256": record["content_sha256"],
            "annotation_version": SCHEMA,
        })
    stats = reviewer_agreement(votes)
    write_csv(output_path, TRAIN_FIELDS, accepted)
    write_csv(unresolved_path, ["sample_id","reason","reviewer_count"], unresolved)
    return {"schema": SCHEMA, "candidates": len(originals), "reviewed_with_consensus": len(accepted),
            "unresolved": len(unresolved), "train_sha256": file_hash(output_path),
            "unresolved_sha256": file_hash(unresolved_path),
            "quality_gate": "two distinct annotators, exact binary agreement, separate factcheck verdict",
            "inter_annotator_reliability": stats,
            "metrics_note": "Do not compute model metrics before group-disjoint holdout evaluation."}

def prioritize_confusing_cases(queue: Path, output: Path) -> dict:
    """Supervisor-only ML uncertainty ranking; never creates training labels.

    Bootstrap outputs are deliberately used as *sampling heuristics*, not truth
    probabilities or evaluation results. Keep this file away from blind reviewers.
    """
    import sys
    project_root = str(Path(__file__).resolve().parents[1])
    if project_root not in sys.path:
        sys.path.insert(0, project_root)
    from news_intelligence import analyze_news

    ranked = []
    with open_csv(queue) as candidates:
        for record in candidates:
            message = (record.get("original_text") or "").strip()
            if not message:
                continue
            response = analyze_news(message)
            scores = [float(x.get("model_reference_score") or 0) for x in response["signals"]]
            # Relative closeness to 0.5 is for review scheduling, NOT a calibrated probability.
            uncertainty = max(0.0, 1.0 - 2.0 * min(abs(x - 0.5) for x in scores))
            disagreement = any(
                (float(x["model_reference_score"]) >= 0.8 and len(x["matched_cues"]) == 0)
                or (float(x["model_reference_score"]) <= 0.2 and len(x["matched_cues"]) > 0)
                for x in response["signals"]
            )
            source_conflict = record.get("source_conflict") == "1"
            priority = round(uncertainty * 40 + 30 * int(disagreement) + 25 * int(source_conflict), 2)
            ranked.append({
                "sample_id": record["sample_id"],
                "document_id": record["document_id"],
                "supervisor_priority": priority,
                "model_uncertainty_rank": round(uncertainty, 4),
                "model_rule_disagreement": int(disagreement),
                "source_reply_conflict": int(source_conflict),
                "investment_signal_reference": round(scores[0], 4),
                "rumor_signal_reference": round(scores[1], 4),
                "model_version": response["model_version"],
                "label_source": "sampling_hint_not_ground_truth",
            })
    ranked.sort(key=lambda r: (-r["supervisor_priority"], r["sample_id"]))
    write_csv(output, list(ranked[0]) if ranked else
              ["sample_id", "document_id", "supervisor_priority", "model_uncertainty_rank",
               "model_rule_disagreement", "source_reply_conflict", "investment_signal_reference",
               "rumor_signal_reference", "model_version", "label_source"], ranked)
    return {"ranked_count": len(ranked), "output_sha256": file_hash(output),
            "model_status": "illustrative model prioritization only, not true labels",
            "workflow": "Assign confusing cases to human review; do not show hints to blind annotators."}

def main() -> None:
    parser = argparse.ArgumentParser(description="FinTrust provenance-first news annotation preparation")
    command = parser.add_subparsers(dest="command", required=True)
    build = command.add_parser("cofacts", help="Prepare unlabelled candidate queue from accepted Cofacts export")
    for arg in ("articles", "article-replies", "replies", "output"):
        build.add_argument("--"+arg, type=Path, required=True)
    build.add_argument("--limit", type=int, default=1200)
    triage = command.add_parser("triage", help="Rank uncertain news for supervisor review; no labels created")
    triage.add_argument("--queue", type=Path, required=True)
    triage.add_argument("--output", type=Path, required=True)
    merge = command.add_parser("reconcile", help="Approve only independently matched human review pairs")
    for arg in ("queue","reviews","output","unresolved"):
        merge.add_argument("--"+arg, type=Path, required=True)
    args = parser.parse_args()
    if args.command == "cofacts":
        result = make_queue(args.articles,args.article_replies,args.replies,args.output,limit=args.limit)
    elif args.command == "triage":
        result = prioritize_confusing_cases(args.queue, args.output)
    else:
        result = reconcile(args.queue,args.reviews,args.output,args.unresolved)
    print(json.dumps(result,ensure_ascii=False,indent=2))

if __name__ == "__main__":
    main()
