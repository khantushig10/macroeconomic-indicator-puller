"""A small HTTP client: retries, polite rate limiting, and an on-disk cache.

The cache exists because these statistical APIs are slow and a full pull walks
hundreds of tables. Re-running a partially failed pull should not re-download
everything that already succeeded.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any, Dict, Optional

import requests
from requests.adapters import HTTPAdapter

try:  # urllib3 >= 2 renamed the argument; support both.
    from urllib3.util.retry import Retry
except ImportError:  # pragma: no cover - urllib3 always ships with requests
    Retry = None  # type: ignore[assignment]

from .errors import HttpError

log = logging.getLogger(__name__)

DEFAULT_USER_AGENT = (
    "macropull/0.1 (+https://github.com/khantushig10/macroeconomic-indicator-puller)"
)


@dataclass
class HttpConfig:
    timeout: float = 60.0
    retries: int = 4
    backoff: float = 1.5
    min_interval: float = 0.3
    user_agent: str = DEFAULT_USER_AGENT
    cache_dir: Optional[str] = None
    cache_ttl: Optional[float] = None
    extra_headers: Dict[str, str] = field(default_factory=dict)


def _build_retry(cfg: HttpConfig):
    if Retry is None:
        return cfg.retries
    status_forcelist = (408, 425, 429, 500, 502, 503, 504)
    kwargs = dict(
        total=cfg.retries,
        connect=cfg.retries,
        read=cfg.retries,
        status=cfg.retries,
        backoff_factor=cfg.backoff,
        status_forcelist=status_forcelist,
        raise_on_status=False,
    )
    try:
        return Retry(allowed_methods=frozenset(["GET", "POST"]), **kwargs)
    except TypeError:  # urllib3 < 2
        return Retry(method_whitelist=frozenset(["GET", "POST"]), **kwargs)


class HttpClient:
    """Thin wrapper over :mod:`requests` with caching and rate limiting."""

    def __init__(self, config: Optional[HttpConfig] = None) -> None:
        self.config = config or HttpConfig()
        self.session = requests.Session()
        adapter = HTTPAdapter(max_retries=_build_retry(self.config))
        self.session.mount("https://", adapter)
        self.session.mount("http://", adapter)
        self.session.headers.update({"User-Agent": self.config.user_agent})
        self.session.headers.update(self.config.extra_headers)
        self._last_request_at = 0.0
        self.stats = {"requests": 0, "cache_hits": 0}

    # ---------------------------------------------------------------- caching

    def _cache_path(self, method: str, url: str, payload: Any) -> Optional[str]:
        if not self.config.cache_dir:
            return None
        blob = json.dumps(
            {"m": method, "u": url, "p": payload}, sort_keys=True, default=str
        )
        digest = hashlib.sha256(blob.encode("utf-8")).hexdigest()[:32]
        return os.path.join(self.config.cache_dir, "{0}.json".format(digest))

    def _read_cache(self, path: Optional[str]) -> Any:
        if not path or not os.path.exists(path):
            return None
        if self.config.cache_ttl is not None:
            age = time.time() - os.path.getmtime(path)
            if age > self.config.cache_ttl:
                return None
        try:
            with open(path, "r", encoding="utf-8") as fh:
                return json.load(fh)
        except (OSError, ValueError):
            return None

    def _write_cache(self, path: Optional[str], payload: Any) -> None:
        if not path:
            return
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False)
            os.replace(tmp, path)
        except OSError as exc:  # caching is best effort, never fatal
            log.debug("could not write cache %s: %s", path, exc)

    # --------------------------------------------------------------- requests

    def _throttle(self) -> None:
        if self.config.min_interval <= 0:
            return
        wait = self._last_request_at + self.config.min_interval - time.monotonic()
        if wait > 0:
            time.sleep(wait)

    def _request_json(
        self,
        method: str,
        url: str,
        params: Optional[Dict[str, Any]] = None,
        json_body: Optional[Dict[str, Any]] = None,
        use_cache: bool = True,
    ) -> Any:
        key_payload = json_body if json_body is not None else params
        cache_path = self._cache_path(method, url, key_payload) if use_cache else None
        cached = self._read_cache(cache_path)
        if cached is not None:
            self.stats["cache_hits"] += 1
            log.debug("cache hit %s %s", method, url)
            return cached

        self._throttle()
        log.debug("%s %s params=%s body=%s", method, url, params, json_body)
        try:
            response = self.session.request(
                method,
                url,
                params=params,
                json=json_body,
                timeout=self.config.timeout,
            )
        except requests.RequestException as exc:
            raise HttpError("request to {0} failed: {1}".format(url, exc), url=url) from exc
        finally:
            self._last_request_at = time.monotonic()
            self.stats["requests"] += 1

        if response.status_code >= 400:
            snippet = (response.text or "")[:300].replace("\n", " ")
            raise HttpError(
                "HTTP {0} from {1}: {2}".format(response.status_code, url, snippet),
                status=response.status_code,
                url=url,
            )

        try:
            payload = response.json()
        except ValueError as exc:
            snippet = (response.text or "")[:300].replace("\n", " ")
            raise HttpError(
                "response from {0} was not JSON: {1}".format(url, snippet), url=url
            ) from exc

        self._write_cache(cache_path, payload)
        return payload

    def get_json(
        self,
        url: str,
        params: Optional[Dict[str, Any]] = None,
        use_cache: bool = True,
    ) -> Any:
        return self._request_json("GET", url, params=params, use_cache=use_cache)

    def post_json(
        self,
        url: str,
        json_body: Dict[str, Any],
        use_cache: bool = True,
    ) -> Any:
        return self._request_json("POST", url, json_body=json_body, use_cache=use_cache)

    def close(self) -> None:
        self.session.close()

    def __enter__(self) -> "HttpClient":
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.close()
