"""Match invoice lines to shipments.

Strategy (cheapest, most certain first):
  1. exact match on normalized (carrier, tracking number)
  2. fuzzy match, restricted ("blocked") to the same carrier and a +/-3 day ship-date
     window so we never compare 20,000 x 20,000 rows. Score is a weighted blend of
     reference, destination, origin and weight similarity (rapidfuzz).

Thresholds are deliberately conservative: a wrong auto-match leads to a wrong dispute
sent to a carrier, which is worse than sending a borderline one to human review.
"""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from rapidfuzz import fuzz

from .models import InvoiceLine, MatchResult, Shipment

AUTO_MATCH = 0.90
REVIEW = 0.75
AMBIGUITY_GAP = 0.03  # top-2 candidates closer than this -> human review
DATE_WINDOW = timedelta(days=3)

_ABBREV = {
    "st": "street", "rd": "road", "ave": "avenue", "blvd": "boulevard", "dr": "drive",
    "ln": "lane", "hwy": "highway", "n": "north", "s": "south", "e": "east", "w": "west",
}
_ALNUM = re.compile(r"[^A-Z0-9]")
_PUNCT = re.compile(r"[^a-z0-9 ]")


def norm_id(value: str) -> str:
    return _ALNUM.sub("", value.upper())


def norm_address(value: str) -> str:
    tokens = _PUNCT.sub(" ", value.lower()).split()
    return " ".join(_ABBREV.get(t, t) for t in tokens)


def _weight_similarity(a: Decimal, b: Decimal) -> float:
    big = max(a, b)
    if big == 0:
        return 1.0
    return float(1 - min(Decimal(1), abs(a - b) / big))


def score_pair(line: InvoiceLine, s: Shipment) -> float:
    ref = fuzz.ratio(norm_id(line.reference), norm_id(s.reference)) / 100
    dest = fuzz.token_sort_ratio(norm_address(line.destination), norm_address(s.destination)) / 100
    orig = fuzz.token_sort_ratio(norm_address(line.origin), norm_address(s.origin)) / 100
    wt = _weight_similarity(line.weight_kg, s.weight_kg)
    return round(0.45 * ref + 0.30 * dest + 0.10 * orig + 0.15 * wt, 4)


def match_lines(lines: list[InvoiceLine], shipments: list[Shipment]) -> dict[str, MatchResult]:
    by_tracking = {(s.carrier, norm_id(s.tracking_number)): s for s in shipments}
    by_carrier: dict[str, list[Shipment]] = defaultdict(list)
    for s in shipments:
        by_carrier[s.carrier].append(s)

    cache: dict[tuple, tuple[Shipment | None, float, str, str]] = {}
    out: dict[str, MatchResult] = {}

    for line in lines:
        ck = (line.carrier, norm_id(line.tracking_number), norm_id(line.reference), line.ship_date)
        if ck not in cache:
            cache[ck] = _match_one(line, by_tracking, by_carrier)
        shipment, score, method, status = cache[ck]
        out[line.key] = MatchResult(
            line_key=line.key,
            shipment_id=shipment.shipment_id if shipment else None,
            score=score,
            method=method,
            status=status,
        )
    return out


def _match_one(line, by_tracking, by_carrier):
    exact = by_tracking.get((line.carrier, norm_id(line.tracking_number)))
    if exact:
        return exact, 1.0, "tracking_exact", "matched"

    candidates = [
        s for s in by_carrier.get(line.carrier, [])
        if abs(s.ship_date - line.ship_date) <= DATE_WINDOW
    ]
    scored = sorted(((score_pair(line, s), s) for s in candidates), key=lambda x: -x[0])
    if not scored or scored[0][0] < REVIEW:
        return None, scored[0][0] if scored else 0.0, "none", "unmatched"

    best_score, best = scored[0]
    ambiguous = len(scored) > 1 and best_score - scored[1][0] < AMBIGUITY_GAP
    status = "matched" if best_score >= AUTO_MATCH and not ambiguous else "review"
    return best, best_score, "fuzzy", status
