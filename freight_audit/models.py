"""Domain models. Plain dataclasses, no Azure imports, so everything is unit-testable.

Money is always Decimal (never float) and rounded to cents with `money()`.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from enum import Enum

CENT = Decimal("0.01")


def money(value) -> Decimal:
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


class ChargeType(str, Enum):
    BASE = "base"
    FUEL = "fuel"
    ACCESSORIAL = "accessorial"


@dataclass(frozen=True)
class InvoiceLine:
    carrier: str
    invoice_id: str
    line_no: int
    tracking_number: str
    reference: str  # customer PO / shipment ref as printed on the invoice
    ship_date: date
    origin: str
    destination: str
    service_level: str  # "standard" | "expedited"
    weight_kg: Decimal
    charge_type: ChargeType
    amount: Decimal
    currency: str = "USD"

    @property
    def key(self) -> str:
        return f"{self.carrier}|{self.invoice_id}|{self.line_no}"


@dataclass(frozen=True)
class Shipment:
    """One row of silver/shipments: ERP shipment enriched with carrier events."""

    shipment_id: str
    carrier: str
    tracking_number: str
    reference: str
    ship_date: date
    origin: str
    destination: str
    booked_service_level: str
    weight_kg: Decimal
    delivered_at: datetime | None = None
    actual_service_level: str | None = None


@dataclass(frozen=True)
class WeightBand:
    up_to_kg: Decimal
    rate_per_kg: Decimal


@dataclass(frozen=True)
class Contract:
    carrier: str
    service_level: str
    bands: tuple[WeightBand, ...]
    min_charge: Decimal
    fuel_cap_pct: Decimal  # e.g. Decimal("0.12") == fuel may be at most 12% of base
    valid_from: date
    valid_to: date

    @staticmethod
    def from_dict(d: dict) -> Contract:
        return Contract(
            carrier=d["carrier"],
            service_level=d["service_level"],
            bands=tuple(
                WeightBand(Decimal(str(b["up_to_kg"])), Decimal(str(b["rate_per_kg"])))
                for b in d["bands"]
            ),
            min_charge=Decimal(str(d["min_charge"])),
            fuel_cap_pct=Decimal(str(d["fuel_cap_pct"])),
            valid_from=date.fromisoformat(d["valid_from"]),
            valid_to=date.fromisoformat(d["valid_to"]),
        )


@dataclass(frozen=True)
class MatchResult:
    line_key: str
    shipment_id: str | None
    score: float
    method: str  # "tracking_exact" | "fuzzy" | "none"
    status: str  # "matched" | "review" | "unmatched"


@dataclass(frozen=True)
class Finding:
    finding_id: str  # deterministic -> safe to upsert on rerun
    code: str
    severity: str  # "dispute" (recoverable $) | "review" (human must look)
    carrier: str
    invoice_id: str
    line_no: int
    tracking_number: str
    shipment_id: str | None
    billed: Decimal
    expected: Decimal
    recoverable: Decimal
    explanation: str


class FindingCode:
    DUPLICATE_CHARGE = "DUPLICATE_CHARGE"
    RATE_MISMATCH = "RATE_MISMATCH"
    SERVICE_LEVEL_MISMATCH = "SERVICE_LEVEL_MISMATCH"
    WEIGHT_OVERSTATED = "WEIGHT_OVERSTATED"
    FUEL_OVER_CAP = "FUEL_OVER_CAP"
    UNMATCHED_LINE = "UNMATCHED_LINE"
    LOW_CONFIDENCE_MATCH = "LOW_CONFIDENCE_MATCH"
    CONTRACT_NOT_FOUND = "CONTRACT_NOT_FOUND"
