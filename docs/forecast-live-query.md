# Live forecast integration

The live job adapter calls scripts.score_quarter.score_company unchanged. Historical results still use risk_scores.json. The existing forecast GET remains read-only for member summaries.

- POST /api/research/risk/forecast/{ticker}/jobs?target_quarter=YYYYQn
- GET /api/research/risk/forecast/jobs/{job_id}
- POST /api/research/risk/forecast/jobs/{job_id}/cancel

Job IDs are random capabilities. Cache hits return a completed record without a job. Poll failures return 400/503, missing/expired job IDs return 404. Cancel prevents publication of the job result and cooperatively stops before the next scoring stage. It cannot interrupt an already-running MOPS HTTP request or atomic save.

Runtime needs FINTRUST_RISK_EXPORT_DIR (writable, containing both original model files and both historical/forecast JSON exports), FINTRUST_LIVE_DIR (writable, separate from historical research), and network access to MOPS. Do not check private model exports into git. The model versions and dependencies must match the training export.

**Candidate only:** jobs and locks are per process; use one persistent worker and instance for this design. Cloud Run's default local filesystem is ephemeral; before production, use durable storage for the download/archive and forecast files and a shared job state/queue or ensure all requests hit one persistent worker. Verify MOPS access/usage terms, resource limits, rate limiting and authentication with the actual deployment. No deployment in this branch.

Member page reads stored forecasts and offers a link to initiate a fresh company query instead of automatically starting bulk downloads. Source URLs in the present export are annual announcement listing links, not individual announcement URLs. Never invent detail links.


Deployment steps, environment variables and the post-deploy check: docs/forecast-deploy.md.
