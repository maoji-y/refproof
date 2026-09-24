"""Polite, rate-limited JSON GETs.

`Transport` holds the pacing and retry logic; subclasses only implement `_fetch`
(urllib for the command line, the browser's fetch for the web app).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlparse

from . import __version__

HOMEPAGE = "https://github.com/maoji-y/refproof"

# Per endpoint class: (max requests in flight, minimum seconds between request starts,
# how long in total to keep retrying after "429 Too Many Requests").
LIMITS: Dict[str, Tuple[int, float, float]] = {
    "crossref-search": (1, 0.34, 120.0),
    "crossref": (2, 0.20, 120.0),
    "doi.org": (4, 0.15, 30.0),
    "datacite": (3, 0.20, 30.0),
    # Anonymous OpenAlex search is throttled under load (429/503 with long Retry-After):
    # wait briefly, then give up for the rest of the run.
    "openalex": (3, 0.12, 15.0),
    "other": (2, 0.25, 30.0),
}


class TransportError(Exception):
    """The request could not be completed (network down, DNS, timeout)."""


class QuotaExceeded(Exception):
    """The service refuses further requests for a long time (e.g. a daily budget)."""


@dataclass
class Response:
    status: int
    data: Any = None                    # parsed JSON, or None
    headers: Dict[str, str] = field(default_factory=dict)   # lowercase names


def endpoint(url: str) -> str:
    host = urlparse(url).netloc.lower()
    if host == "api.crossref.org":
        return "crossref-search" if "query" in url else "crossref"
    if host in ("doi.org", "dx.doi.org", "data.crosscite.org"):
        return "doi.org"
    if host == "api.openalex.org":
        return "openalex"
    if host == "api.datacite.org":
        return "datacite"
    return "other"


class Transport:
    def __init__(self) -> None:
        self._sems: Dict[str, asyncio.Semaphore] = {}
        self._next: Dict[str, float] = {}
        self._interval: Dict[str, float] = {}

    async def _fetch(self, url: str, headers: Dict[str, str]) -> Response:
        raise NotImplementedError

    def _cached(self, url: str, headers: Dict[str, str]) -> Optional[Response]:
        return None

    def _store(self, url: str, headers: Dict[str, str], resp: Response) -> None:
        pass

    async def get(self, url: str, headers: Optional[Dict[str, str]] = None) -> Response:
        headers = headers or {}
        hit = self._cached(url, headers)
        if hit is not None:
            return hit
        ep = endpoint(url)
        conc, gap, patience = LIMITS[ep]
        sem = self._sems.setdefault(ep, asyncio.Semaphore(conc))
        resp = Response(0)
        waited = 0.0
        attempts = 6
        for attempt in range(attempts):
            async with sem:
                now = time.monotonic()
                start = max(now, self._next.get(ep, 0.0))
                self._next[ep] = start + self._interval.get(ep, gap)
                if start > now:
                    await asyncio.sleep(start - now)
                try:
                    resp = await self._fetch(url, headers)
                except TransportError:
                    if attempt == attempts - 1:
                        raise
                    await asyncio.sleep(1.5 * (attempt + 1))
                    continue
            self._adapt(ep, resp.headers)
            if resp.status == 429 or resp.status >= 500:
                wait = _retry_after(resp.headers)
                wait = wait if wait is not None else 2.0 * (attempt + 1)
                if waited + wait > patience:
                    if resp.status in (429, 503):
                        raise QuotaExceeded(f"{urlparse(url).netloc} is busy and asked to "
                                            f"retry in {wait:.0f} s")
                    return resp
                # Hold back every queued request to this endpoint, not just this one.
                self._next[ep] = max(self._next.get(ep, 0.0), time.monotonic() + wait)
                waited += wait
                await asyncio.sleep(wait)
                continue
            if resp.status in (200, 404, 410):
                self._store(url, headers, resp)
            return resp
        if resp.status == 429:
            raise QuotaExceeded(f"{urlparse(url).netloc} keeps answering 429 Too Many Requests")
        return resp

    def _adapt(self, ep: str, headers: Dict[str, str]) -> None:
        """Follow Crossref's advertised limit (X-Rate-Limit-Limit per X-Rate-Limit-Interval)."""
        lim, per = headers.get("x-rate-limit-limit"), headers.get("x-rate-limit-interval")
        if lim and per:
            try:
                gap = float(per.rstrip("s")) / max(1.0, float(lim))
            except ValueError:
                return
            self._interval[ep] = max(LIMITS[ep][1], gap * 1.1)


def _retry_after(headers: Dict[str, str]) -> Optional[float]:
    v = headers.get("retry-after")
    try:
        return float(v) if v is not None else None
    except ValueError:
        return None


def user_agent(mailto: str = "") -> str:
    ua = f"refproof/{__version__} (+{HOMEPAGE}"
    return ua + (f"; mailto:{mailto})" if mailto else ")")


class UrllibTransport(Transport):
    """Standard-library HTTP for the command line, with an optional on-disk cache."""

    def __init__(self, mailto: str = "", cache_dir: Optional[Path] = None,
                 ttl_days: float = 14.0) -> None:
        super().__init__()
        self.ua = user_agent(mailto)
        self.cache_dir = cache_dir
        self.ttl = ttl_days * 86400
        if cache_dir:
            cache_dir.mkdir(parents=True, exist_ok=True)

    def _path(self, url: str, headers: Dict[str, str]) -> Optional[Path]:
        if not self.cache_dir:
            return None
        key = hashlib.sha256((url + "|" + headers.get("Accept", "")).encode()).hexdigest()
        return self.cache_dir / f"{key[:40]}.json"

    def _cached(self, url, headers):
        p = self._path(url, headers)
        if not p or not p.exists() or time.time() - p.stat().st_mtime > self.ttl:
            return None
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            return Response(d["status"], d["data"], {})
        except (OSError, ValueError, KeyError):
            return None

    def _store(self, url, headers, resp):
        p = self._path(url, headers)
        if p:
            try:
                p.write_text(json.dumps({"status": resp.status, "data": resp.data}),
                             encoding="utf-8")
            except OSError:
                pass

    async def _fetch(self, url, headers):
        return await asyncio.to_thread(self._blocking, url, headers)

    def _blocking(self, url: str, headers: Dict[str, str]) -> Response:
        import urllib.error
        import urllib.request
        req = urllib.request.Request(url, headers={"User-Agent": self.ua, **headers})
        try:
            with urllib.request.urlopen(req, timeout=40) as r:
                status, body, hdrs = r.status, r.read(), r.headers
        except urllib.error.HTTPError as e:
            status, body, hdrs = e.code, e.read() or b"", e.headers
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise TransportError(str(e)) from e
        try:
            data = json.loads(body.decode("utf-8")) if body else None
        except (UnicodeDecodeError, ValueError):
            data = None
        return Response(status, data, {k.lower(): v for k, v in (hdrs or {}).items()})


def default_cache_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_CACHE_HOME") \
        or str(Path.home() / ".cache")
    return Path(base) / "refproof"
