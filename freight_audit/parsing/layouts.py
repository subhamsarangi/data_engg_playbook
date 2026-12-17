"""Per-carrier CSV layouts as DATA, not code.

Adding a carrier with a CSV format = adding one CsvLayout entry (and a test).
This is exactly the kind of messy, carrier-specific logic that is painful in ADF
(dozens of near-identical Data Flows) but trivial in Python.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from freight_audit.models import ChargeType


@dataclass(frozen=True)
class CsvLayout:
    carrier: str
    columns: dict[str, str]  # canonical field -> header in the carrier's file
    date_format: str
    delimiter: str = ","
    decimal_comma: bool = False  # "1.234,56" instead of "1,234.56"
    weight_unit: str = "kg"  # "kg" | "lb"
    service_map: dict[str, str] = field(default_factory=dict)
    charge_map: dict[str, ChargeType] = field(default_factory=dict)
    currency: str = "USD"


SWIFTFREIGHT = CsvLayout(
    carrier="swiftfreight",
    columns={
        "invoice_id": "InvoiceNo",
        "line_no": "Line",
        "tracking_number": "Tracking",
        "reference": "CustRef",
        "ship_date": "ShipDate",
        "origin": "Origin",
        "destination": "Dest",
        "service_level": "Service",
        "weight": "WeightKg",
        "charge_type": "ChargeCode",
        "amount": "Amount",
    },
    date_format="%Y-%m-%d",
    service_map={"STD": "standard", "EXP": "expedited"},
    charge_map={"FRT": ChargeType.BASE, "FSC": ChargeType.FUEL, "ACC": ChargeType.ACCESSORIAL},
)

NORTHSTAR = CsvLayout(
    carrier="northstar",
    columns={
        "invoice_id": "InvoiceRef",
        "line_no": "LineNo",
        "tracking_number": "ConsignmentNo",
        "reference": "CustomerRef",
        "ship_date": "Date",
        "origin": "From",
        "destination": "To",
        "service_level": "Product",
        "weight": "WeightLb",
        "charge_type": "Type",
        "amount": "Total",
    },
    date_format="%d/%m/%Y",
    delimiter=";",
    decimal_comma=True,
    weight_unit="lb",
    service_map={"Economy": "standard", "Express": "expedited"},
    charge_map={
        "Freight": ChargeType.BASE,
        "Fuel": ChargeType.FUEL,
        "Accessorial": ChargeType.ACCESSORIAL,
    },
)

CSV_LAYOUTS: dict[str, CsvLayout] = {l.carrier: l for l in (SWIFTFREIGHT, NORTHSTAR)}
