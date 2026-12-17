"""Mock carrier API: HMAC-signed requests, opaque cursor pagination, rate limiting and
injectable failures. Stdlib only. Serves any number of carriers under /<carrier>/v1/events.

Run standalone against generated data:
    python -m mock_carrier_api.server --lake .local_lake --port 8081 --throttle-every 4
"""
from __future__ import annotations

import argparse
import base64
import json
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from freight_audit.carrier_api.signing import verify


def _enc(offset: int) -> str:
    return base64.urlsafe_b64encode(json.dumps({"o": offset}).encode()).decode()


def _dec(cursor: str) -> int:
    return json.loads(base64.urlsafe_b64decode(cursor.encode()))["o"]


class MockCarrierServer:
    def __init__(self, datasets: dict[str, list[dict]], *, credentials: dict[str, tuple[str, str]] | None = None,
                 port: int = 0, throttle_every: int | None = None, fail_first: int = 0, max_page: int = 100):
        self.datasets = datasets
        self.credentials = credentials or {c: (f"{c}-key", f"{c}-secret") for c in datasets}
        self.throttle_every = throttle_every  # every Nth request gets a 429
        self.fail_first = fail_first  # first N requests get a 500
        self.max_page = max_page
        self.request_count = 0
        self.rate_limited = 0
        self._lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):  # silence
                pass

            def _send(self, code, body=None, headers=None):
                data = json.dumps(body or {}).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                with outer._lock:
                    outer.request_count += 1
                    n = outer.request_count
                if n <= outer.fail_first:
                    return self._send(500, {"error": "boom"})

                parsed = urlparse(self.path)
                parts = parsed.path.strip("/").split("/")
                if len(parts) != 3 or parts[1:] != ["v1", "events"] or parts[0] not in outer.datasets:
                    return self._send(404, {"error": "not found"})
                carrier = parts[0]
                key, secret = outer.credentials[carrier]
                if self.headers.get("X-Api-Key") != key or not verify(
                    secret, self.headers.get("X-Signature"), "GET", self.path, self.headers.get("X-Timestamp", "")
                ):
                    return self._send(401, {"error": "bad signature"})

                if outer.throttle_every and n % outer.throttle_every == 0:
                    with outer._lock:
                        outer.rate_limited += 1
                    return self._send(429, {"error": "slow down"}, {"Retry-After": "1"})

                q = parse_qs(parsed.query)
                since = datetime.fromisoformat(q["since"][0])
                until = datetime.fromisoformat(q["until"][0])
                limit = min(int(q.get("limit", ["100"])[0]), outer.max_page)
                offset = _dec(q["cursor"][0]) if "cursor" in q else 0
                rows = [e for e in outer.datasets[carrier]
                        if since <= datetime.fromisoformat(e["occurred_at"]) < until]
                chunk = rows[offset: offset + limit]
                nxt = _enc(offset + limit) if offset + limit < len(rows) else None
                self._send(200, {"events": chunk, "next_cursor": nxt})

        self._httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.port = self._httpd.server_address[1]
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self):
        self._thread.start()
        return self

    def stop(self):
        self._httpd.shutdown()
        self._httpd.server_close()

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()


if __name__ == "__main__":
    from pathlib import Path

    ap = argparse.ArgumentParser()
    ap.add_argument("--lake", default=".local_lake")
    ap.add_argument("--port", type=int, default=8081)
    ap.add_argument("--throttle-every", type=int, default=None)
    ap.add_argument("--max-page", type=int, default=100)
    a = ap.parse_args()
    data = {p.name.removesuffix("_events.json"): json.loads(p.read_text())
            for p in (Path(a.lake) / "bronze/mock_api").glob("*_events.json")}
    srv = MockCarrierServer(data, port=a.port, throttle_every=a.throttle_every, max_page=a.max_page)
    print(f"Mock carrier API on {srv.base_url} for {list(data)}  (key=<carrier>-key, secret=<carrier>-secret)")
    srv._httpd.serve_forever()
