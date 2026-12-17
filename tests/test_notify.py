from decimal import Decimal as D

from freight_audit.notify import post_webhook, summarize, to_markdown, to_teams_payload

F = [
    {"severity": "dispute", "carrier": "a", "invoice_id": "I1", "line_no": 1, "code": "RATE_MISMATCH",
     "recoverable": D("10.00"), "explanation": "x"},
    {"severity": "dispute", "carrier": "b", "invoice_id": "I2", "line_no": 3, "code": "DUPLICATE_CHARGE",
     "recoverable": D("50.00"), "explanation": "y"},
    {"severity": "review", "carrier": "a", "invoice_id": "I1", "line_no": 2, "code": "UNMATCHED_LINE",
     "recoverable": D(0), "explanation": "z"},
]


def test_summary_totals_and_ordering():
    s = summarize(F)
    assert s["dispute_count"] == 2 and s["review_count"] == 1
    assert s["recoverable_total"] == D("60.00")
    assert list(s["by_carrier"]) == ["b", "a"] and s["top"][0]["invoice_id"] == "I2"


def test_markdown_and_teams_payload():
    s = summarize(F)
    assert "$60.00 recoverable" in to_markdown("run1", s)
    card = to_teams_payload("run1", s)["attachments"][0]["content"]
    assert card["type"] == "AdaptiveCard"


def test_post_webhook_raises_on_http_error():
    class R:
        status_code = 500
        def raise_for_status(self): raise RuntimeError("500")
    class S:
        def post(self, *a, **k): return R()
    try:
        post_webhook("http://x", {}, S())
        assert False
    except RuntimeError:
        pass
