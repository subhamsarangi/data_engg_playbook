"""Build and send the dispute summary. Formatting is pure (testable); sending is one
small function. Teams "Workflows" webhooks accept an Adaptive Card wrapped in a
`message` envelope (the old Office 365 connector webhooks are being retired)."""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

import requests


def summarize(findings: list[dict], top_n: int = 5) -> dict:
    disputes = [f for f in findings if f["severity"] == "dispute"]
    reviews = [f for f in findings if f["severity"] == "review"]
    by_carrier: dict[str, Decimal] = defaultdict(lambda: Decimal(0))
    by_code: dict[str, Decimal] = defaultdict(lambda: Decimal(0))
    for f in disputes:
        by_carrier[f["carrier"]] += f["recoverable"]
        by_code[f["code"]] += f["recoverable"]
    top = sorted(disputes, key=lambda f: f["recoverable"], reverse=True)[:top_n]
    return {
        "dispute_count": len(disputes),
        "review_count": len(reviews),
        "recoverable_total": sum((f["recoverable"] for f in disputes), Decimal(0)),
        "by_carrier": dict(sorted(by_carrier.items(), key=lambda kv: -kv[1])),
        "by_code": dict(sorted(by_code.items(), key=lambda kv: -kv[1])),
        "top": [
            {k: f[k] for k in ("carrier", "invoice_id", "line_no", "code", "recoverable", "explanation")}
            for f in top
        ],
    }


def to_markdown(run_id: str, s: dict) -> str:
    lines = [
        f"**Freight audit {run_id}**: {s['dispute_count']} disputes, "
        f"${s['recoverable_total']:,.2f} recoverable, {s['review_count']} need review.",
        "",
        "By carrier: " + ", ".join(f"{c} ${v:,.2f}" for c, v in s["by_carrier"].items()),
        "By cause: " + ", ".join(f"{c} ${v:,.2f}" for c, v in s["by_code"].items()),
        "",
        "Top disputes:",
    ]
    for t in s["top"]:
        lines.append(f"- {t['carrier']} {t['invoice_id']} #{t['line_no']} {t['code']} ${t['recoverable']:,.2f}: {t['explanation']}")
    return "\n".join(lines)


def to_teams_payload(run_id: str, s: dict) -> dict:
    return {
        "type": "message",
        "attachments": [
            {
                "contentType": "application/vnd.microsoft.card.adaptive",
                "content": {
                    "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
                    "type": "AdaptiveCard",
                    "version": "1.4",
                    "body": [
                        {"type": "TextBlock", "weight": "Bolder", "size": "Medium",
                         "text": f"Freight audit {run_id}: ${s['recoverable_total']:,.2f} recoverable"},
                        {"type": "TextBlock", "wrap": True, "text": to_markdown(run_id, s)},
                    ],
                },
            }
        ],
    }


def post_webhook(url: str, payload: dict, session=None) -> int:
    resp = (session or requests).post(url, json=payload, timeout=15)
    resp.raise_for_status()
    return resp.status_code
