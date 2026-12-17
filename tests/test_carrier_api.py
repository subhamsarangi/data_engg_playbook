
import pytest

from freight_audit.carrier_api import signing
from freight_audit.carrier_api.client import CarrierApiError, CarrierClient, RateLimited
from mock_carrier_api.server import MockCarrierServer

SINCE, UNTIL = "2026-01-01T00:00:00+00:00", "2027-01-01T00:00:00+00:00"


def events(n):
    return [{"carrier": "acme", "tracking_number": f"T{i}", "event_type": "delivered",
             "occurred_at": f"2026-11-{1 + i % 28:02d}T10:00:00+00:00"} for i in range(n)]


def client(srv, secret="acme-secret", **kw):
    return CarrierClient(f"{srv.base_url}/acme", "acme-key", secret, sleep=lambda s: None, **kw)


def test_signature_roundtrip_and_tamper_detection():
    sig = signing.sign("s", "GET", "/x?a=1", "1000")
    assert signing.verify("s", sig, "GET", "/x?a=1", "1000", now=1000)
    assert not signing.verify("s", sig, "GET", "/x?a=2", "1000", now=1000)   # query tampered
    assert not signing.verify("wrong", sig, "GET", "/x?a=1", "1000", now=1000)
    assert not signing.verify("s", sig, "GET", "/x?a=1", "1000", now=1000 + 301)  # replay window


def test_paginates_with_cursor_until_exhausted():
    with MockCarrierServer({"acme": events(250)}, max_page=100) as srv:
        c, cursor, seen = client(srv), None, []
        while True:
            p = c.fetch_page(since=SINCE, until=UNTIL, cursor=cursor)
            seen += p.events
            cursor = p.next_cursor
            if not cursor:
                break
    assert len(seen) == 250 and len({e["tracking_number"] for e in seen}) == 250


def test_bad_secret_is_rejected():
    with MockCarrierServer({"acme": events(5)}) as srv:
        with pytest.raises(CarrierApiError, match="401"):
            client(srv, secret="nope").fetch_page(since=SINCE, until=UNTIL)


def test_429_surfaces_as_rate_limited_with_retry_after():
    with MockCarrierServer({"acme": events(5)}, throttle_every=1) as srv:
        with pytest.raises(RateLimited) as exc:
            client(srv).fetch_page(since=SINCE, until=UNTIL)
    assert exc.value.retry_after == 1.0


def test_transient_500s_are_retried_with_fresh_signature():
    with MockCarrierServer({"acme": events(5)}, fail_first=2) as srv:
        page = client(srv).fetch_page(since=SINCE, until=UNTIL)
        assert len(page.events) == 5 and srv.request_count == 3


def test_persistent_500s_eventually_raise():
    with MockCarrierServer({"acme": events(5)}, fail_first=99) as srv:
        with pytest.raises(CarrierApiError):
            client(srv, max_retries=2).fetch_page(since=SINCE, until=UNTIL)
