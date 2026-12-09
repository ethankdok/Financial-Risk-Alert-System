"""Per-visitor request limits for the public forecast endpoints (no login needed).

In-memory sliding windows, one set per Flask process. Cached results cost nothing: only a request that starts a new live
download is counted (see research_routes.start_forecast_job). The whole service has a second, shared cap on new downloads per
hour in fintrust_backend/app/services/forecast_jobs.py.
"""
from __future__ import annotations

import os
import threading
import time
from collections import deque


class SlidingWindow:
    def __init__(self, limit: int, seconds: float, clock=time.monotonic):
        self.limit, self.seconds, self.clock = limit, seconds, clock
        self._hits: dict[str, deque] = {}
        self._lock = threading.Lock()

    def _trim(self, q: deque, now: float):
        while q and now - q[0] >= self.seconds:
            q.popleft()

    def retry_after(self, key: str) -> int:
        """0 when `key` may go on, else the seconds until it may. Does not count."""
        with self._lock:
            now = self.clock()
            q = self._hits.get(key)
            if not q:
                return 0
            self._trim(q, now)
            return 0 if len(q) < self.limit else int(self.seconds - (now - q[0])) + 1

    def hit(self, key: str):
        with self._lock:
            now = self.clock()
            q = self._hits.setdefault(key, deque())
            self._trim(q, now)
            q.append(now)
            if len(self._hits) > 20000:  # forget visitors whose window is empty
                for k in [k for k, v in self._hits.items() if not v or now - v[-1] >= self.seconds]:
                    del self._hits[k]


def client_ip(headers, remote_addr: str | None, hops: int | None = None) -> str:
    """The visitor's address behind Cloud Run / Firebase Hosting. X-Forwarded-For is client-appendable, so only the entry
    written by our own proxy is trusted: the `hops`-th from the right (FINTRUST_TRUSTED_PROXY_HOPS, default 1)."""
    hops = hops if hops is not None else int(os.getenv("FINTRUST_TRUSTED_PROXY_HOPS") or 1)
    parts = [p.strip() for p in (headers.get("X-Forwarded-For") or "").split(",") if p.strip()]
    if parts and 1 <= hops <= len(parts):
        return parts[-hops]
    return remote_addr or "unknown"


def forecast_limits():
    """(new live queries per visitor, any forecast request per visitor)."""
    return (SlidingWindow(int(os.getenv("FINTRUST_JOB_LIMIT") or 6), float(os.getenv("FINTRUST_JOB_WINDOW") or 600)),
            SlidingWindow(int(os.getenv("FINTRUST_FORECAST_REQ_LIMIT") or 300), 60))
