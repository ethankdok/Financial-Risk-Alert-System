"""Offline regression for the job contract. No production data/source requests."""
import asyncio
import os
import sys
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from app.routers import live_query as q
from app.services import live_query_worker as w


class LiveQueryTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {"APP_ENV":"development","DATASTORE_BACKEND":"sqlite"})
        self.env.start()
        q._local.clear()
        q._local_gate.update(active={},starts=[])

    def tearDown(self):
        self.env.stop()

    def test_exact_quarter_dependencies(self):
        self.assertEqual(set(q.required_periods("2025Q3")), {"2025Q3","2025Q2","2024Q3","2024Q4","2023Q3","2023Q4","2022Q3","2022Q4"})
        self.assertEqual(q.required_periods("2025Q4"), ["2025Q4","2025Q3","2024Q4","2023Q4"])
        self.assertEqual(q.required_periods("2025Q3")[0], "2025Q3")

    def test_report_type_dispatch(self):
        from app.services import dual_model as d
        annual=q.new_job(q.JobInput(ticker="8927",period="2025Q4",report_type="annual"))
        quarter=q.new_job(q.JobInput(ticker="8927",period="2025Q4",report_type="quarter"))
        self.assertEqual(annual["required_periods"],["2025Q4","2024Q4","2023Q4"])
        self.assertIn("2025Q3",quarter["required_periods"])
        for job,kind in ((annual,"annual"),(quarter,"quarter")):
            job.update(stage="model",company={"ticker":"8927"})
            self.assertEqual(q.worker_data(job)["report_type"],kind)
            with patch.object(d,"core"),patch.object(d,"archive",return_value={}),patch.object(d,"live_features",return_value={}),patch.object(d,"infer_features",side_effect=lambda payload,source:payload):
                results=d.company_models("8927","2025Q4",[],kind)
                self.assertEqual([r["report_type"] for r in results],[kind])
        with self.assertRaises(HTTPException):
            q.new_job(q.JobInput(ticker="8927",period="2025Q3",report_type="annual"))
        with patch.object(q,"latest_period",return_value="2026Q3"):
            self.assertEqual(q.new_job(q.JobInput(ticker="8927",report_type="annual"))["period"],"2025Q4")
            self.assertEqual(q.new_job(q.JobInput(ticker="8927",report_type="quarter"))["period"],"2026Q3")

    def test_dual_model_stage_and_text_privacy(self):
        job=q.new_job(q.JobInput(ticker="1806",period="2025Q3"))
        job.update(company={"ticker":"1806"},stage="calculate",periods=[{"period":"2025Q3","_model_text":{"x":"private"}}])
        job=q.claim(job)
        job=q.accept(job,job["lease"],{"ok":True,"data":{}})
        self.assertEqual(job["stage"],"model")
        self.assertNotIn("_model_text",q.public(job)["periods"][0])
        job=q.claim(job)
        job=q.accept(job,job["lease"],{"ok":True,"data":[{"prediction":"Y"}]})
        self.assertEqual(job["risk_models"][0]["prediction"],"Y")
        self.assertNotIn("_model_text",job["periods"][0])
        self.assertEqual(job["stage"],"news")

    def test_cancel_ready_job_and_release_slot(self):
        j=q.start(q.JobInput(ticker="1806",period="2025Q3"))
        self.assertEqual(j["state"],"ready")
        j=q.mutate(j["id"],q.cancel_change)
        self.assertEqual(j["state"],"cancelled")
        self.assertNotIn(j["id"],q._local_gate["active"])
        self.assertEqual(q.mutate(j["id"],q.claim)["state"],"cancelled")

    def test_active_cancel_fences_late_worker(self):
        j=q.start(q.JobInput(ticker="1806",period="2025Q3"))
        j=q.mutate(j["id"],q.claim)
        lease=j["lease"]
        with self.assertRaises(HTTPException):
            q.mutate(j["id"],q.claim)
        c=q.mutate(j["id"],q.cancel_change)
        self.assertEqual(c["state"],"cancelling")
        self.assertIn(j["id"],q._local_gate["active"])
        c=q.mutate(j["id"],lambda job:q.accept(job,lease,{"ok":True,"data":{"name":"late"}}))
        self.assertNotIn("company",c)
        c=q.mutate(j["id"],lambda job:q.finish_cancelled(job,lease))
        self.assertEqual(c["state"],"cancelled")
        self.assertNotIn(j["id"],q._local_gate["active"])

    def test_upstream_refusal_stops_downloads(self):
        j=q.start(q.JobInput(ticker="1806",period="2025Q3"))
        j=q.claim(j)
        j=q.accept(j,j["lease"],{"ok":True,"data":{"ticker":"1806","name":"冠軍"}})
        j=q.claim(j)
        self.assertEqual(q.worker_data(j)["period"],"2025Q3")
        j=q.accept(j,j["lease"],{"ok":True,"data":{"period":"2025Q3","status":"blocked"}})
        self.assertEqual(j["stage"],"calculate")
        self.assertEqual(len(j["periods"]),len(j["required_periods"]))
        self.assertTrue(all(r["status"]=="not_attempted" for r in j["periods"][1:]))

    def test_official_stages_preserve_partial_results(self):
        job=q.new_job(q.JobInput(ticker="1806",period="2025Q3"))
        job.update(company={"ticker":"1806","name":"冠軍","market":"上市"},stage="screen",news={"articles":[]})
        job=q.claim(job)
        job=q.accept(job,job["lease"],{"ok":True,"data":[]})
        self.assertEqual(job["stage"],"disclosures")
        job=q.claim(job)
        job=q.accept(job,job["lease"],{"ok":True,"data":{"status":"ok","items":[{"title":"法說會公告"}]}})
        self.assertEqual(job["stage"],"conferences")
        job=q.claim(job)
        job=q.accept(job,job["lease"],{"ok":False})
        self.assertEqual(job["state"],"complete")
        self.assertEqual(job["disclosures"]["items"][0]["title"],"法說會公告")
        self.assertEqual(job["conferences"]["status"],"source_unavailable")

    def test_job_gate_and_invalid_period(self):
        for _ in range(q.MAX_ACTIVE):
            q.start(q.JobInput(ticker="1806",period="2025Q3"))
        with self.assertRaises(HTTPException) as exc:
            q.start(q.JobInput(ticker="1806",period="2025Q3"))
        self.assertEqual(exc.exception.status_code,429)
        with self.assertRaises(HTTPException):
            q.new_job(q.JobInput(ticker="1806",period="2099Q4"))

    def test_official_directory_and_rss(self):
        company=w.find_company([{"公司代號":"2330","公司簡稱":"台積電","公司名稱":"台灣積體電路","營利事業統一編號":"22099131"}],"2330","上市")
        self.assertEqual(company["tax_id"],"22099131")
        raw=("<rss><channel><item><title>台積電公告</title>"
             "<description>（中央社）台積電財報內容</description>"
             "<link>https://www.cna.com.tw/news/afe/fixture.aspx</link></item>"
             "<item><title>另一家公司</title><link>https://www.cna.com.tw/news/afe/other.aspx</link></item>"
             "</channel></rss>").encode()
        result=w.parse_news(raw,company)
        self.assertEqual(len(result),1)
        self.assertEqual(result[0]["source"],"中央通訊社")
        self.assertIn("（中央社）",result[0]["lead"])

    @unittest.skipUnless(os.name=="posix","Cloud Run process group test")
    def test_process_group_kill(self):
        async def check():
            proc=await asyncio.create_subprocess_exec(sys.executable,"-c","import time; time.sleep(60)",start_new_session=True)
            await asyncio.wait_for(q.kill_group(proc),timeout=3)
            self.assertIsNotNone(proc.returncode)
        asyncio.run(check())

    @unittest.skipUnless(os.name=="posix","Cloud Run process group test")
    def test_execute_really_stops_on_cancel(self):
        async def check():
            j=q.start(q.JobInput(ticker="1806",period="2025Q3"))
            j=q.mutate(j["id"],q.claim)
            proc=await asyncio.create_subprocess_exec(sys.executable,"-c","import time; time.sleep(60)",start_new_session=True)
            class Request:
                async def is_disconnected(self):return False
            async def cancel():
                await asyncio.sleep(.1)
                q.mutate(j["id"],q.cancel_change)
            async def existing_process(*args,**kwargs):
                return proc
            task=asyncio.create_task(cancel())
            with patch.object(q.asyncio,"create_subprocess_exec",side_effect=existing_process):
                result=await asyncio.wait_for(q.execute(j,Request()),timeout=8)
            await task
            self.assertIsNone(result)
            self.assertIsNotNone(proc.returncode)
            self.assertEqual(q.mutate(j["id"],lambda job:q.finish_cancelled(job,j["lease"]))["state"],"cancelled")
        asyncio.run(check())


if __name__=="__main__":
    unittest.main()
