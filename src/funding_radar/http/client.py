"""Cliente HTTP respetuoso con las fuentes.

- Límite de peticiones por host (intervalo mínimo configurable por fuente).
- Reintentos con backoff exponencial ante errores de red, 429 y 5xx (respeta Retry-After).
- robots.txt (configurable) y User-Agent identificable.
- Caché en disco con TTL + peticiones condicionales (ETag / Last-Modified).
- Almacén de evidencias por SHA-256 (`EvidenceStore`): se conserva el documento original.
"""
from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
import urllib.robotparser
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from tenacity import (
    RetryError,
    retry,
    retry_if_exception,
    stop_after_attempt,
    wait_random_exponential,
)

from funding_radar.settings import Settings, get_settings

log = logging.getLogger(__name__)


class FetchError(RuntimeError):
    def __init__(self, url: str, message: str, status: int | None = None):
        super().__init__(f"{message} [{status}] {url}")
        self.url, self.status = url, status


class RobotsDisallowed(FetchError):
    pass


class _Retryable(Exception):
    def __init__(self, status: int | None, retry_after: float | None = None):
        self.status, self.retry_after = status, retry_after


@dataclass
class FetchResult:
    url: str
    status: int
    content: bytes
    content_type: str | None
    from_cache: bool
    fetched_at: datetime
    headers: dict[str, str]

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.content).hexdigest()

    def json(self) -> Any:
        return json.loads(self.content)

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", errors="replace")


class RateLimiter:
    def __init__(self, default_interval: float):
        self.default_interval = default_interval
        self._last: dict[str, float] = {}
        self._intervals: dict[str, float] = {}
        self._lock = threading.Lock()

    def set_interval(self, host: str, seconds: float) -> None:
        self._intervals[host] = seconds

    def wait(self, host: str) -> None:
        with self._lock:
            interval = self._intervals.get(host, self.default_interval)
            now = time.monotonic()
            wait_for = self._last.get(host, 0) + interval - now
            if wait_for > 0:
                time.sleep(wait_for)
            self._last[host] = time.monotonic()


class PoliteClient:
    def __init__(self, settings: Settings | None = None, transport: httpx.BaseTransport | None = None,
                 cache_dir: Path | None = None):
        self.s = settings or get_settings()
        self.limiter = RateLimiter(self.s.default_min_interval_s)
        self.cache_dir = cache_dir or (Path(self.s.data_dir) / "http_cache")
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        headers = {"User-Agent": self.s.user_agent + (f" {self.s.contact_url}" if self.s.contact_url else "")}
        self._client = httpx.Client(timeout=self.s.http_timeout_s, headers=headers, follow_redirects=True,
                                    transport=transport)
        self._robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}

    # ------------------------------------------------------------------ robots
    def allowed(self, url: str) -> bool:
        if not self.s.respect_robots_txt:
            return True
        p = urlparse(url)
        base = f"{p.scheme}://{p.netloc}"
        if base not in self._robots:
            rp = urllib.robotparser.RobotFileParser()
            try:
                r = self._client.get(base + "/robots.txt", timeout=10)
                if r.status_code == 200:
                    rp.parse(r.text.splitlines())
                    self._robots[base] = rp
                else:
                    self._robots[base] = None  # sin robots.txt => permitido
            except httpx.HTTPError:
                self._robots[base] = None
        rp = self._robots[base]
        return True if rp is None else rp.can_fetch(self.s.user_agent, url)

    # ------------------------------------------------------------------ cache
    def _cache_key(self, method: str, url: str, params: dict | None, body: Any) -> str:
        raw = json.dumps([method, url, params or {}, body], sort_keys=True, default=str)
        return hashlib.sha256(raw.encode()).hexdigest()

    def _cache_read(self, key: str) -> tuple[dict, bytes] | None:
        meta_p, body_p = self.cache_dir / f"{key}.json", self.cache_dir / f"{key}.bin"
        if meta_p.exists() and body_p.exists():
            return json.loads(meta_p.read_text()), body_p.read_bytes()
        return None

    def _cache_write(self, key: str, meta: dict, body: bytes) -> None:
        (self.cache_dir / f"{key}.bin").write_bytes(body)
        (self.cache_dir / f"{key}.json").write_text(json.dumps(meta))

    # ------------------------------------------------------------------ fetch
    def fetch(self, url: str, *, method: str = "GET", params: dict | None = None, files: Any = None,
              data: Any = None, min_interval_s: float | None = None, ttl_s: int | None = None,
              use_cache: bool = True, check_robots: bool = True) -> FetchResult:
        host = urlparse(url).netloc
        if min_interval_s is not None:
            self.limiter.set_interval(host, min_interval_s)
        if check_robots and not self.allowed(url):
            raise RobotsDisallowed(url, "robots.txt no permite esta URL")

        ttl = self.s.cache_ttl_s if ttl_s is None else ttl_s
        cache_body = {"files": str(files), "data": data} if (files or data) else None
        key = self._cache_key(method, url, params, cache_body)
        cached = self._cache_read(key) if use_cache else None
        cond_headers: dict[str, str] = {}
        if cached:
            meta, body = cached
            age = time.time() - meta["ts"]
            if age < ttl:
                return FetchResult(url, meta["status"], body, meta.get("ct"), True,
                                   datetime.fromtimestamp(meta["ts"], UTC), meta.get("headers", {}))
            if method == "GET":
                if meta.get("etag"):
                    cond_headers["If-None-Match"] = meta["etag"]
                if meta.get("last_modified"):
                    cond_headers["If-Modified-Since"] = meta["last_modified"]

        try:
            resp = self._request_with_retry(method, url, host, params=params, files=files, data=data,
                                            headers=cond_headers)
        except FetchError:
            raise
        except RetryError as e:  # agotados los reintentos
            last = e.last_attempt.exception()
            status = getattr(last, "status", None)
            raise FetchError(url, f"Reintentos agotados: {last!r}", status) from e

        now = datetime.now(UTC)
        if resp.status_code == 304 and cached:
            meta, body = cached
            meta["ts"] = time.time()
            self._cache_write(key, meta, body)
            return FetchResult(url, meta["status"], body, meta.get("ct"), True, now, meta.get("headers", {}))
        if resp.status_code >= 400:
            raise FetchError(url, "Respuesta HTTP de error", resp.status_code)

        body = resp.content
        headers = {k.lower(): v for k, v in resp.headers.items() if k.lower() in ("etag", "last-modified", "content-type")}
        if use_cache:
            self._cache_write(key, {"ts": time.time(), "status": resp.status_code, "ct": resp.headers.get("content-type"),
                                    "etag": resp.headers.get("etag"), "last_modified": resp.headers.get("last-modified"),
                                    "headers": headers}, body)
        return FetchResult(str(resp.url), resp.status_code, body, resp.headers.get("content-type"), False, now, headers)

    def _request_with_retry(self, method: str, url: str, host: str, **kw: Any) -> httpx.Response:
        @retry(stop=stop_after_attempt(self.s.http_max_retries), wait=wait_random_exponential(multiplier=2, max=60),
               retry=retry_if_exception(lambda e: isinstance(e, (_Retryable, httpx.TransportError))), reraise=False)
        def _do() -> httpx.Response:
            self.limiter.wait(host)
            resp = self._send_capped(method, url, **kw)
            if resp.status_code == 429 or resp.status_code >= 500:
                ra = resp.headers.get("retry-after")
                retry_after = float(ra) if ra and ra.isdigit() else None
                if retry_after:
                    time.sleep(min(retry_after, 120))
                log.warning("HTTP %s en %s; reintentando", resp.status_code, url)
                raise _Retryable(resp.status_code, retry_after)
            return resp

        return _do()

    def _send_capped(self, method: str, url: str, **kw: Any) -> httpx.Response:
        """Descarga en streaming y corta si la respuesta supera FR_HTTP_MAX_BYTES (memoria acotada)."""
        limit = self.s.http_max_bytes
        req = self._client.build_request(method, url, **kw)
        resp = self._client.send(req, stream=True)
        try:
            declared = resp.headers.get("content-length")
            if declared and declared.isdigit() and int(declared) > limit:
                raise FetchError(url, f"Respuesta demasiado grande ({int(declared) // 1_000_000} MB)", resp.status_code)
            body = bytearray()
            for chunk in resp.iter_bytes():
                body.extend(chunk)
                if len(body) > limit:
                    raise FetchError(url, f"Respuesta demasiado grande (> {limit // 1_000_000} MB)", resp.status_code)
        finally:
            resp.close()
        resp._content = bytes(body)  # respuesta ya leída: .content/.json() funcionan como siempre
        return resp

    def close(self) -> None:
        self._client.close()


class EvidenceStore:
    """Guarda el contenido original (JSON, HTML, PDF) bajo data/evidence/<sha[:2]>/<sha>."""

    def __init__(self, root: Path | None = None):
        self.root = root or (Path(get_settings().data_dir) / "evidence")
        self.root.mkdir(parents=True, exist_ok=True)

    def put(self, content: bytes, suffix: str = "") -> tuple[str, Path]:
        sha = hashlib.sha256(content).hexdigest()
        d = self.root / sha[:2]
        d.mkdir(exist_ok=True)
        path = d / f"{sha}{suffix}"
        if not path.exists():
            path.write_bytes(content)
        return sha, path
