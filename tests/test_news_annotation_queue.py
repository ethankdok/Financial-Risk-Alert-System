from __future__ import annotations

import csv
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from scripts.build_news_annotation_queue import make_queue, reconcile, open_csv, CANDIDATE_FIELDS, prioritize_confusing_cases

def zipped_csv(path: Path, rows: list[dict]) -> None:
    import io
    txt = io.StringIO(newline="")
    writer = csv.DictWriter(txt, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(path.stem+".csv", txt.getvalue())

class NewsQueueTests(unittest.TestCase):
    def prepare(self, base: Path):
        articles = [
            {"id":"a1","articleType":"TEXT","status":"NORMAL","text":"保證獲利，快加LINE跟老師進群組帶單，現在就匯款買進這檔股票。","createdAt":"2025-04-01"},
            {"id":"a2","articleType":"TEXT","status":"NORMAL","text":"公司公告最新季度營收與營業毛利率，相關財報資料請參考證交所公開資訊觀測站。","createdAt":"2025-04-02"},
            {"id":"a3","articleType":"TEXT","status":"NORMAL","text":"匿名高層透露某公司獲利有重大問題，聽說內線消息即將公開，官方尚未證實。","createdAt":"2025-04-03"},
            {"id":"a4","articleType":"TEXT","status":"BLOCKED","text":"投資群組股票保證獲利 快加入群","createdAt":"2025-04-01"},
            {"id":"a5","articleType":"IMAGE","status":"NORMAL","text":"投資群組股票保證獲利 快加入群","createdAt":"2025-04-01"},
        ]
        join = [
            {"articleId":"a1","replyId":"r1","replyType":"RUMOR","status":"NORMAL","positiveFeedbackCount":"5","negativeFeedbackCount":"0"},
            {"articleId":"a2","replyId":"r2","replyType":"NOT_RUMOR","status":"NORMAL","positiveFeedbackCount":"7","negativeFeedbackCount":"0"},
            {"articleId":"a3","replyId":"r1","replyType":"RUMOR","status":"NORMAL","positiveFeedbackCount":"1","negativeFeedbackCount":"0"},
            {"articleId":"a3","replyId":"r2","replyType":"NOT_RUMOR","status":"NORMAL","positiveFeedbackCount":"1","negativeFeedbackCount":"0"},
            {"articleId":"a1","replyId":"r3","replyType":"OPINIONATED","status":"DELETED","positiveFeedbackCount":"0","negativeFeedbackCount":"0"},
        ]
        replies = [
            {"id":"r1","type":"RUMOR","reference":"https://tfc-taiwan.org.tw/","text":"查核回覆"},
            {"id":"r2","type":"NOT_RUMOR","reference":"https://www.twse.com.tw/","text":"查核回覆"},
            {"id":"r3","type":"OPINIONATED","reference":"","text":"意見"},
        ]
        files = [base/"articles.csv.zip", base/"article_replies.csv.zip", base/"replies.csv.zip"]
        for path, rows in zip(files, (articles,join,replies)):
            zipped_csv(path, rows)
        return files

    def test_candidate_join_conflicts_and_no_auto_gold_labels(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = self.prepare(root)
            queue = root/"candidates.csv"
            manifest = make_queue(*paths,queue,limit=20)
            with open_csv(queue) as reader:
                rows = list(reader)
            self.assertEqual(len(rows),3)
            by_article = {r["article_id"]: r for r in rows}
            self.assertEqual(by_article["a3"]["source_reply_type"], "CONFLICTING_REPLIES")
            self.assertEqual(by_article["a1"]["source_reply_type"], "RUMOR")
            self.assertEqual(by_article["a2"]["source_reply_type"], "NOT_RUMOR")
            self.assertEqual(by_article["a3"]["suggested_review_bucket"], "conflicting")
            self.assertTrue(all(r["investment_inducement"]=="" and r["unverified_claim_cues"]=="" for r in rows))
            self.assertTrue(all(r["label_source"]=="source_hint_only" for r in rows))
            self.assertTrue(all(r["source_url"].startswith("https://cofacts.tw/article/") for r in rows))
            self.assertEqual(manifest["output_count"],3)
            self.assertEqual(manifest["input_sha256"].keys(), {x.name for x in paths})
            self.assertTrue((root/"candidates.manifest.json").exists())
            with open_csv(root/"candidates_blind.csv") as r:
                blind=list(r)
            self.assertEqual(len(blind),3)
            self.assertEqual(set(blind[0]), {"sample_id", "document_id", "original_text", "article_created_at"})
            self.assertNotIn("source_reply_type", blind[0])
            make_queue(*paths,root/"candidates_again.csv",limit=20)
            with open_csv(root/"candidates_again.csv") as r:
                self.assertEqual(rows,list(r))

    def test_model_confusion_triage_has_no_ground_truth(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            queue=root/"candidate.csv"
            make_queue(*self.prepare(root),queue,limit=12)
            out=root/"supervisor_triage.csv"
            report=prioritize_confusing_cases(queue,out)
            self.assertEqual(report["ranked_count"],3)
            with open_csv(out) as reader:
                rows=list(reader)
            self.assertEqual(len(rows),3)
            self.assertEqual({r["sample_id"] for r in rows},
                             {r["sample_id"] for r in list(open_csv(queue).__enter__())} if False else
                             set(x["sample_id"] for x in self._read_queue(queue)))
            self.assertTrue(all(r["label_source"]=="sampling_hint_not_ground_truth" for r in rows))
            self.assertTrue(all(0<=float(r["model_uncertainty_rank"])<=1 for r in rows))
            self.assertNotIn("investment_inducement",rows[0])

    @staticmethod
    def _read_queue(path):
        with open_csv(path) as r:
            return list(r)

    def test_dual_review_promotes_consensus_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            queue=root/"candidates.csv"
            make_queue(*self.prepare(root), queue, limit=12)
            with open_csv(queue) as r:
                candidates=list(r)
            self.assertEqual(len(candidates),3)
            votes=[]
            for i, candidate in enumerate(candidates):
                for j in range(2):
                    votes.append({
                        "sample_id":candidate["sample_id"],"reviewer_id":"reviewer-"+str(j),
                        "investment_inducement": "1" if i==0 else "0",
                        "unverified_claim_cues": "1" if i==1 else "0",
                        "factcheck_verdict": "not_checked",
                        "factcheck_reference_url": "",
                        "review_notes":"Independent reviewer decision"
                    })
            votes[-1]["investment_inducement"]="1" if votes[-1]["investment_inducement"]=="0" else "0"
            reviews=root/"reviews.csv"
            headers=list(votes[0])
            with reviews.open("w", encoding="utf-8", newline="") as f:
                writer=csv.DictWriter(f, fieldnames=headers)
                writer.writeheader();writer.writerows(votes)
            accepted=root/"approved.csv";unresolved=root/"unresolved.csv"
            result=reconcile(queue,reviews,accepted,unresolved)
            self.assertEqual(result["reviewed_with_consensus"],2)
            self.assertEqual(result["unresolved"],1)
            reliability=result["inter_annotator_reliability"]
            self.assertEqual(reliability["investment_inducement"]["pair_count"],3)
            self.assertGreaterEqual(reliability["unverified_claim_cues"]["agreement"],0)
            with open_csv(accepted) as r:
                labels=list(r)
            self.assertTrue(all(r["label_source"]=="human_verified" for r in labels))
            self.assertTrue(all(r["document_id"].startswith("cofacts-") for r in labels))
            with open_csv(unresolved) as r:
                self.assertIn("disagreement",next(r)["reason"])

    def test_misinformation_verdict_requires_external_reference(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            queue=root/"queue.csv"
            make_queue(*self.prepare(root), queue, limit=2)
            with open_csv(queue) as rows:
                sample=next(rows)["sample_id"]
            review=root/"bad_review.csv"
            with review.open("w",encoding="utf-8",newline="") as f:
                writer=csv.DictWriter(f,fieldnames=["sample_id","reviewer_id","investment_inducement","unverified_claim_cues","factcheck_verdict","factcheck_reference_url"])
                writer.writeheader()
                writer.writerow({"sample_id":sample,"reviewer_id":"A","investment_inducement":"0","unverified_claim_cues":"0","factcheck_verdict":"false","factcheck_reference_url":""})
            with self.assertRaisesRegex(ValueError,"fact-check reference"):
                reconcile(queue,review,root/"accepted.csv",root/"unresolved.csv")

if __name__=="__main__":
    unittest.main()
