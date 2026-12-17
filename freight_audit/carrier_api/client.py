from __future__ import annotations

import random
import time
from dataclasses import dataclass
from urllib.parse import urlencode, urlparse

import requests

from .signing import sign


class RateLimited(Exception):
    def __init__(self, retry_after: float):
        super().__init__(f"rate limited, retry after {retry_after}s")
        self.retry_after = retry_after


class CarrierApiError(Exception):
    pass


@dataclass
class Page:
    events: list[dict]
    next_cursor: str | None


class CarrierClient:
    """One page per call. Why not loop inside the client?

    * 429s: we DON'T sleep here. We raise RateLimited and let the caller decide. Inside a
      Durable orchestration the right response is a durable timer (free while waiting),
      not a function instance burning money in time.sleep().
    * 5xx / network blips: retried here with exponential backoff + jitter (short waits).
    """

    def __init__(self, base_url: str, api_key: str, api_secret: str, *, session=None,
                 max_retries: int = 3, sleep=time.sleep, clock=time.time, timeout: float = 20.0):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.api_secret = api_secret
        self.session = session or requests.Session()
        self.max_retries = max_retries
        self._sleep = sleep
        self._clock = clock
        self.timeout = timeout

    def fetch_page(self, *, since: str, until: str, cursor: str | None = None, limit: int = 100) -> Page:
        params = [("since", since), ("until", until), ("limit", str(limit))]
        if cursor:
            params.append(("cursor", cursor))
        url = f"{self.base_url}/v1/events?{urlencode(params)}"
        parsed = urlparse(url)
        path_and_query = f"{parsed.path}?{parsed.query}"

        for attempt in range(self.max_retries + 1):
            ts = str(int(self._clock()))  # re-sign on every attempt: timestamp must be fresh
            headers = {
                "X-Api-Key": self.api_key,
                "X-Timestamp": ts,
                "X-Signature": sign(self.api_secret, "GET", path_and_query, ts),
            }
            try:
                resp = self.session.get(url, headers=headers, timeout=self.timeout)
            except requests.RequestException as exc:
                if attempt == self.max_retries:
                    raise CarrierApiError(f"network error: {exc}") from exc
                self._backoff(attempt)
                continue

            if resp.status_code == 429:
                raise RateLimited(float(resp.headers.get("Retry-After", "5")))
            if resp.status_code >= 500:
                if attempt == self.max_retries:
                    raise CarrierApiError(f"server error {resp.status_code}")
                self._backoff(attempt)
                continue
            if resp.status_code != 200:
                raise CarrierApiError(f"unexpected status {resp.status_code}: {resp.text[:200]}")
            body = resp.json()
            return Page(events=body["events"], next_cursor=body.get("next_cursor"))
        raise CarrierApiError("unreachable")

    def _backoff(self, attempt: int) -> None:
        self._sleep(min(30.0, (2 ** attempt) * 0.5) + random.uniform(0, 0.25))
