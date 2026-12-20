"""Polite HTTP client: identifies itself, retries on 429/5xx, honours Retry-After."""
import time
import logging

import requests

from . import config

log = logging.getLogger(__name__)


class HttpClient:
    def __init__(self, min_interval: float = 1.0, max_retries: int = 6, session=None):
        self.s = session or requests.Session()
        self.s.headers.update({"User-Agent": config.USER_AGENT, "Accept": "application/json"})
        self.min_interval = min_interval
        self.max_retries = max_retries
        self._last = 0.0

    def get_json(self, url: str, params: dict | None = None, headers: dict | None = None, auth=None):
        r = self._get(url, params, headers, auth)
        return r.json(), r.url

    def get_bytes(self, url: str, params: dict | None = None, headers: dict | None = None, auth=None) -> bytes:
        return self._get(url, params, headers, auth).content

    def _get(self, url, params=None, headers=None, auth=None):
        for attempt in range(self.max_retries + 1):
            wait = self.min_interval - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()
            try:
                r = self.s.get(url, params=params, headers=headers, auth=auth, timeout=config.HTTP_TIMEOUT)
            except requests.RequestException as e:
                if attempt == self.max_retries:
                    raise
                log.warning("network error %s, retrying", e)
                time.sleep(2 ** attempt)
                continue
            if r.status_code == 429 or r.status_code >= 500:
                if attempt == self.max_retries:
                    r.raise_for_status()
                retry_after = r.headers.get("Retry-After")
                delay = float(retry_after) if retry_after and retry_after.isdigit() else 2 ** attempt * 2
                log.warning("HTTP %s from %s, sleeping %.0fs", r.status_code, url, delay)
                time.sleep(min(delay, 300))
                continue
            r.raise_for_status()
            return r
        raise RuntimeError("unreachable")
