from datetime import date
from decimal import Decimal as D

from freight_audit.matching import match_lines, norm_address, norm_id
from freight_audit.models import ChargeType, InvoiceLine, Shipment


def ship(i, trk, ref, dest, d=date(2026, 11, 5), wt="40"):
    return Shipment(f"S{i}", "acme", trk, ref, d, "10 Main Street, Chicago, IL", dest, "standard", D(wt))


def line(trk, ref, dest, d=date(2026, 11, 5), wt="40", orig="10 Main Street, Chicago, IL"):
    return InvoiceLine("acme", "I1", 1, trk, ref, d, orig, dest, "standard", D(wt), ChargeType.BASE, D(10))


def test_normalizers():
    assert norm_id(" ab-12 3") == "AB123"
    assert norm_address("12 Oak Ave., Dallas, TX") == "12 oak avenue dallas tx"


def test_exact_tracking_match_ignores_formatting():
    s = ship(1, "AB123456", "PO-1", "5 Oak Avenue, Dallas, TX")
    m = match_lines([line("ab-123456", "zzz", "elsewhere")], [s])
    r = next(iter(m.values()))
    assert (r.shipment_id, r.method, r.status) == ("S1", "tracking_exact", "matched")


def test_fuzzy_match_survives_tracking_typo_and_address_abbreviation():
    s = ship(1, "AB123456", "PO-100234", "5 Oak Avenue, Dallas, TX")
    r = next(iter(match_lines([line("AB12345", "PO-100234", "5 Oak Ave, Dallas, TX")], [s]).values()))
    assert (r.shipment_id, r.method, r.status) == ("S1", "fuzzy", "matched")


def test_single_char_reference_typo_still_auto_matches():
    s = ship(1, "AB123456", "PO-100234", "5 Oak Avenue, Dallas, TX")
    r = next(iter(match_lines([line("AB12345", "PO-100235", "5 Oak Ave, Dallas, TX")], [s]).values()))
    assert r.status == "matched"


def test_unrelated_shipment_is_unmatched():
    s = ship(1, "AB123456", "PO-1", "5 Oak Avenue, Dallas, TX")
    r = next(iter(match_lines([line("ZZ999", "PO-777", "99 Pine Road, Miami, FL", wt="5")], [s]).values()))
    assert (r.shipment_id, r.status) == (None, "unmatched")


def test_outside_date_window_is_not_a_candidate():
    s = ship(1, "AB123456", "PO-100234", "5 Oak Avenue, Dallas, TX", d=date(2026, 10, 1))
    r = next(iter(match_lines([line("AB12345", "PO-100234", "5 Oak Avenue, Dallas, TX")], [s]).values()))
    assert r.status == "unmatched"


def test_two_near_identical_candidates_go_to_review():
    a = ship(1, "AB111111", "PO-100234", "5 Oak Avenue, Dallas, TX")
    b = ship(2, "AB222222", "PO-100234", "5 Oak Avenue, Dallas, TX")
    r = next(iter(match_lines([line("AB1", "PO-100234", "5 Oak Avenue, Dallas, TX")], [a, b]).values()))
    assert r.status == "review"
