from datetime import date
from decimal import Decimal as D

from freight_audit.models import (
    ChargeType,
    Contract,
    FindingCode,
    InvoiceLine,
    MatchResult,
    Shipment,
)
from freight_audit.rules import (
    billed_keys,
    expected_base_charge,
    find_contract,
    validate_batch,
)

CONTRACT_STD = Contract.from_dict({
    "carrier": "acme", "service_level": "standard", "min_charge": "8.00", "fuel_cap_pct": "0.12",
    "valid_from": "2026-01-01", "valid_to": "2026-12-31",
    "bands": [{"up_to_kg": 10, "rate_per_kg": 2.0}, {"up_to_kg": 100, "rate_per_kg": 1.5},
              {"up_to_kg": 100000, "rate_per_kg": 1.0}],
})
CONTRACT_EXP = Contract.from_dict({
    "carrier": "acme", "service_level": "expedited", "min_charge": "8.00", "fuel_cap_pct": "0.12",
    "valid_from": "2026-01-01", "valid_to": "2026-12-31",
    "bands": [{"up_to_kg": 100000, "rate_per_kg": 3.0}]})
CONTRACTS = [CONTRACT_STD, CONTRACT_EXP]

SHIP = Shipment("S1", "acme", "TRK1", "PO-1", date(2026, 11, 5), "1 A St, X", "2 B St, Y", "standard", D(40))


def line(ln=1, ctype=ChargeType.BASE, amount="60.00", service="standard", weight="40", trk="TRK1", inv="INV1"):
    return InvoiceLine("acme", inv, ln, trk, "PO-1", date(2026, 11, 5), "1 A St, X", "2 B St, Y",
                       service, D(weight), ctype, D(amount))


def run(lines, history=None):
    matches = {l.key: MatchResult(l.key, "S1", 1.0, "tracking_exact", "matched") for l in lines}
    return validate_batch(lines, matches, {"S1": SHIP}, CONTRACTS, history)


def codes(findings):
    return [f.code for f in findings]


def test_expected_charge_bands_and_minimum():
    assert expected_base_charge(CONTRACT_STD, D(5)) == D("10.00")   # 5 * 2.0
    assert expected_base_charge(CONTRACT_STD, D(3)) == D("8.00")    # min charge
    assert expected_base_charge(CONTRACT_STD, D(40)) == D("60.00")  # 40 * 1.5
    assert expected_base_charge(CONTRACT_STD, D(5000)) == D("5000.00")  # open-ended last band


def test_correct_invoice_has_no_findings():
    assert run([line(1), line(2, ChargeType.FUEL, "7.20")]) == []  # 12% of 60 = 7.20


def test_rate_mismatch():
    f = run([line(amount="66.00")])
    assert codes(f) == [FindingCode.RATE_MISMATCH]
    assert f[0].recoverable == D("6.00") and f[0].expected == D("60.00")


def test_tolerance_ignores_rounding_noise():
    assert run([line(amount="60.01")]) == []


def test_underbilling_is_not_a_dispute():
    assert run([line(amount="50.00")]) == []


def test_service_level_mismatch_beats_other_causes():
    f = run([line(amount="120.00", service="expedited")])  # 40kg*3.0 expedited
    assert codes(f) == [FindingCode.SERVICE_LEVEL_MISMATCH]
    assert f[0].recoverable == D("60.00")


def test_weight_overstated():
    f = run([line(amount="90.00", weight="60")])  # billed 60kg at 1.5 = 90 vs shipped 40kg
    assert codes(f) == [FindingCode.WEIGHT_OVERSTATED]
    assert f[0].recoverable == D("30.00")


def test_weight_within_tolerance_falls_to_rate_mismatch():
    assert codes(run([line(amount="66.00", weight="41")])) == [FindingCode.RATE_MISMATCH]


def test_fuel_over_cap():
    f = run([line(2, ChargeType.FUEL, "10.00")])
    assert codes(f) == [FindingCode.FUEL_OVER_CAP]
    assert f[0].recoverable == D("2.80")  # 10.00 - 7.20


def test_fuel_cap_uses_contract_base_not_inflated_billed_base():
    f = run([line(1, amount="100.00"), line(2, ChargeType.FUEL, "12.00")])  # 12% of billed 100
    assert FindingCode.FUEL_OVER_CAP in codes(f) and FindingCode.RATE_MISMATCH in codes(f)


def test_duplicate_within_batch_not_double_counted():
    f = run([line(1, amount="66.00"), line(2, amount="66.00")])
    assert sorted(codes(f)) == [FindingCode.DUPLICATE_CHARGE, FindingCode.RATE_MISMATCH]
    dup = next(x for x in f if x.code == FindingCode.DUPLICATE_CHARGE)
    assert dup.recoverable == D("66.00") and dup.line_no == 2


def test_duplicate_against_history():
    history = billed_keys([line(1, inv="OLD")])
    assert codes(run([line(1, inv="NEW")], history)) == [FindingCode.DUPLICATE_CHARGE]


def test_unmatched_and_low_confidence_need_review_not_dispute():
    l1, l2 = line(1), line(2, ctype=ChargeType.FUEL, amount="7.20")
    matches = {l1.key: MatchResult(l1.key, None, 0.2, "none", "unmatched"),
               l2.key: MatchResult(l2.key, "S1", 0.8, "fuzzy", "review")}
    f = validate_batch([l1, l2], matches, {"S1": SHIP}, CONTRACTS)
    assert {x.code: x.severity for x in f} == {
        FindingCode.UNMATCHED_LINE: "review", FindingCode.LOW_CONFIDENCE_MATCH: "review"}
    assert all(x.recoverable == 0 for x in f)


def test_missing_contract_is_review():
    assert codes(run([line(amount="999.00")], None)) == [FindingCode.RATE_MISMATCH]
    ship = Shipment("S1", "acme", "TRK1", "PO-1", date(2027, 3, 1), "a", "b", "standard", D(40))
    l = InvoiceLine("acme", "I", 1, "TRK1", "PO-1", date(2027, 3, 1), "a", "b", "standard", D(40), ChargeType.BASE, D(60))
    m = {l.key: MatchResult(l.key, "S1", 1.0, "tracking_exact", "matched")}
    assert codes(validate_batch([l], m, {"S1": ship}, CONTRACTS)) == [FindingCode.CONTRACT_NOT_FOUND]


def test_finding_ids_are_deterministic():
    a, b = run([line(amount="66.00")]), run([line(amount="66.00")])
    assert a[0].finding_id == b[0].finding_id


def test_find_contract_respects_validity_window():
    assert find_contract(CONTRACTS, "acme", "standard", date(2025, 12, 31)) is None
