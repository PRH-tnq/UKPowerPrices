"""HTTP session with retries, polite rate limiting and an optional disk cache."""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

USER_AGENT = "UKPowerPrices-pipeline/1.0 (+research; contact via site)"


def make_session() -> requests.Session:
    s = requests.Session()
    retry = Retry(total=5, backoff_factor=1.5, status_forcelist=(429, 500, 502, 503, 504),
                  allowed_methods=("GET", "POST"), respect_retry_after_header=True)
    s.mount("https://", HTTPAdapter(max_retries=retry, pool_maxsize=8))
    s.mount("http://", HTTPAdapter(max_retries=retry))
    s.headers["User-Agent"] = USER_AGENT
    return s


class Http:
    def __init__(self, cache_dir: Path | None = None, min_interval: float = 0.25):
        self.s = make_session()
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self.min_interval = min_interval
        self._last = 0.0

    def _wait(self):
        dt = time.monotonic() - self._last
        if dt < self.min_interval:
            time.sleep(self.min_interval - dt)
        self._last = time.monotonic()

    def get(self, url: str, params: dict | None = None, cache: bool = False, timeout: int = 60,
            as_json: bool = True, headers: dict | None = None):
        key = None
        if cache and self.cache_dir:
            key = hashlib.sha1((url + json.dumps(params or {}, sort_keys=True)).encode()).hexdigest()
            path = self.cache_dir / f"{key}.cache"
            if path.exists():
                raw = path.read_bytes()
                return json.loads(raw) if as_json else raw
        self._wait()
        r = self.s.get(url, params=params, timeout=timeout, headers=headers)
        r.raise_for_status()
        if key:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            (self.cache_dir / f"{key}.cache").write_bytes(r.content)
        return r.json() if as_json else r.content

    def post_json(self, url: str, body: dict, timeout: int = 120, headers: dict | None = None):
        """POST a JSON body (retried like GET) and return the decoded JSON."""
        self._wait()
        r = self.s.post(url, json=body, timeout=timeout, headers={"Content-Type": "application/json", **(headers or {})})
        r.raise_for_status()
        return r.json()

    def get_once(self, url: str, params: dict | None = None, timeout: int = 20, as_json: bool = True):
        """One attempt, no retries — for sources that can hang without answering (FRED from some
        networks). A stalled source then costs `timeout` seconds instead of several minutes."""
        self._wait()
        r = requests.get(url, params=params, timeout=timeout, headers={"User-Agent": USER_AGENT})
        r.raise_for_status()
        return r.json() if as_json else r.content

