"""Contract rules engine: pure functions, no I/O, exhaustively unit-tested.

Design choices worth knowing:
* One ROOT-CAUSE finding per base-charge line (service level > weight > rate), so the
  recoverable amount is never double counted.
* Expected charges come from the SHIPMENT (what the ERP says was booked/shipped) and the
  CONTRACT, never from what the carrier billed.
* Under-billing is not a dispute. Only overbilling beyond a small tolerance is flagged.
* Finding IDs are deterministic hashes, so rerunning a pipeline (ADF retries!) produces
  the same IDs and the gold load can safely upsert.
"""
from __future__ import annotations

import hashlib
from decimal import Decimal

from .models import (
    ChargeType,
    Contract,
    Finding,
    FindingCode,
    InvoiceLine,
    MatchResult,
    Shipment,
    money,
)

TOLERANCE = Decimal("0.02")  # dollars
WEIGHT_TOLERANCE_PCT = Decimal("0.05")  # billed weight may exceed shipped weight by 5%


def find_contract(contracts, carrier, service_level, on_date) -> Contract | None:
    for c in contracts:
        if (
            c.carrier == carrier
            and c.service_level == service_level
            and c.valid_from <= on_date <= c.valid_to
        ):
            return c
    return None


def expected_base_charge(contract: Contract, weight_kg: Decimal) -> Decimal:
    """Whole-shipment banded pricing: pick the band the weight falls in, charge
    weight x rate, never less than the minimum charge. Beyond the last band the last
    band's rate applies."""
    bands = sorted(contract.bands, key=lambda b: b.up_to_kg)
    rate = bands[-1].rate_per_kg
    for band in bands:
        if weight_kg <= band.up_to_kg:
            rate = band.rate_per_kg
            break
    return max(contract.min_charge, money(weight_kg * rate))


def _fid(*parts) -> str:
    return hashlib.sha1("|".join(map(str, parts)).encode()).hexdigest()[:16]


def _finding(line: InvoiceLine, code: str, severity: str, shipment_id, billed, expected, recoverable, why):
    return Finding(
        finding_id=_fid(line.carrier, line.invoice_id, line.line_no, code),
        code=code,
        severity=severity,
        carrier=line.carrier,
        invoice_id=line.invoice_id,
        line_no=line.line_no,
        tracking_number=line.tracking_number,
        shipment_id=shipment_id,
        billed=money(billed),
        expected=money(expected),
        recoverable=money(recoverable),
        explanation=why,
    )


def check_base(line, shipment, contracts) -> list[Finding]:
    contract = find_contract(contracts, line.carrier, shipment.booked_service_level, line.ship_date)
    if contract is None:
        return [_finding(line, FindingCode.CONTRACT_NOT_FOUND, "review", shipment.shipment_id,
                         line.amount, 0, 0,
                         f"No {shipment.booked_service_level} contract for {line.carrier} on {line.ship_date}")]
    expected = expected_base_charge(contract, shipment.weight_kg)
    variance = line.amount - expected
    if variance <= TOLERANCE:
        return []

    if line.service_level != shipment.booked_service_level:
        code = FindingCode.SERVICE_LEVEL_MISMATCH
        why = (f"Billed as {line.service_level} but shipment was booked {shipment.booked_service_level}; "
               f"contract rate for {shipment.booked_service_level} is {expected}")
    elif line.weight_kg > shipment.weight_kg * (1 + WEIGHT_TOLERANCE_PCT):
        code = FindingCode.WEIGHT_OVERSTATED
        why = f"Billed weight {line.weight_kg}kg exceeds shipped weight {shipment.weight_kg}kg"
    else:
        code = FindingCode.RATE_MISMATCH
        why = f"Billed {line.amount} but contract rate for {shipment.weight_kg}kg is {expected}"
    return [_finding(line, code, "dispute", shipment.shipment_id, line.amount, expected, variance, why)]


def check_fuel(line, shipment, contracts) -> list[Finding]:
    contract = find_contract(contracts, line.carrier, shipment.booked_service_level, line.ship_date)
    if contract is None:
        return []  # reported once, on the base line
    cap = money(contract.fuel_cap_pct * expected_base_charge(contract, shipment.weight_kg))
    if line.amount > cap + TOLERANCE:
        return [_finding(line, FindingCode.FUEL_OVER_CAP, "dispute", shipment.shipment_id,
                         line.amount, cap, line.amount - cap,
                         f"Fuel surcharge {line.amount} exceeds contract cap "
                         f"{contract.fuel_cap_pct:.0%} of base = {cap}")]
    return []


def validate_batch(
    lines: list[InvoiceLine],
    matches: dict[str, MatchResult],
    shipments: dict[str, Shipment],
    contracts: list[Contract],
    billed_history: set[tuple] | None = None,
) -> list[Finding]:
    """Validate a batch of lines.

    billed_history: duplicate keys already seen on *earlier* invoices (loaded from gold),
    so a carrier re-billing last month's shipment is caught too.
    """
    seen = set(billed_history or ())
    findings: list[Finding] = []

    for line in sorted(lines, key=lambda l: (l.carrier, l.invoice_id, l.line_no)):
        dup_key = (line.carrier, line.tracking_number, line.charge_type.value, str(line.amount))
        match = matches.get(line.key)

        if dup_key in seen:
            findings.append(_finding(line, FindingCode.DUPLICATE_CHARGE, "dispute",
                                     match.shipment_id if match else None,
                                     line.amount, 0, line.amount,
                                     "Identical charge already billed for this shipment"))
            continue  # skip other checks: don't double count
        seen.add(dup_key)

        if match is None or match.status == "unmatched" or match.shipment_id is None:
            findings.append(_finding(line, FindingCode.UNMATCHED_LINE, "review", None,
                                     line.amount, 0, 0, "No shipment found for this invoice line"))
            continue
        if match.status == "review":
            findings.append(_finding(line, FindingCode.LOW_CONFIDENCE_MATCH, "review", match.shipment_id,
                                     line.amount, 0, 0,
                                     f"Fuzzy match score {match.score:.2f} needs human confirmation"))
            continue

        shipment = shipments[match.shipment_id]
        if line.charge_type == ChargeType.BASE:
            findings.extend(check_base(line, shipment, contracts))
        elif line.charge_type == ChargeType.FUEL:
            findings.extend(check_fuel(line, shipment, contracts))
        # ACCESSORIAL: pass-through for now (extension exercise in the README)

    return findings


def billed_keys(lines: list[InvoiceLine]) -> set[tuple]:
    return {(l.carrier, l.tracking_number, l.charge_type.value, str(l.amount)) for l in lines}
