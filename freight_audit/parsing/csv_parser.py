from __future__ import annotations

import csv
import io
from datetime import datetime
from decimal import Decimal

from freight_audit.models import InvoiceLine, money

from .common import ParseError, ParseResult, parse_amount
from .layouts import CsvLayout

LB_TO_KG = Decimal("0.45359237")


def parse_csv(data: bytes, layout: CsvLayout) -> ParseResult:
    """Parse one carrier CSV. Bad rows are collected as errors ("rejects"), they never
    fail the whole file: one malformed row out of 5,000 shouldn't block the invoice."""
    text = data.decode("utf-8-sig")  # tolerate BOM from Excel exports
    reader = csv.DictReader(io.StringIO(text), delimiter=layout.delimiter)
    result = ParseResult()
    missing = [h for h in layout.columns.values() if h not in (reader.fieldnames or [])]
    if missing:
        result.errors.append(ParseError(0, f"missing columns: {missing}"))
        return result

    c = layout.columns
    for i, row in enumerate(reader, start=2):  # row 1 is the header
        try:
            weight = parse_amount(row[c["weight"]], layout.decimal_comma)
            if layout.weight_unit == "lb":
                weight = (weight * LB_TO_KG).quantize(Decimal("0.001"))
            result.lines.append(
                InvoiceLine(
                    carrier=layout.carrier,
                    invoice_id=row[c["invoice_id"]].strip(),
                    line_no=int(row[c["line_no"]]),
                    tracking_number=row[c["tracking_number"]].strip(),
                    reference=row[c["reference"]].strip(),
                    ship_date=datetime.strptime(row[c["ship_date"]].strip(), layout.date_format).date(),
                    origin=row[c["origin"]].strip(),
                    destination=row[c["destination"]].strip(),
                    service_level=layout.service_map[row[c["service_level"]].strip()],
                    weight_kg=weight.quantize(Decimal("0.001")),
                    charge_type=layout.charge_map[row[c["charge_type"]].strip()],
                    amount=money(parse_amount(row[c["amount"]], layout.decimal_comma)),
                    currency=layout.currency,
                )
            )
        except (KeyError, ValueError) as exc:
            result.errors.append(ParseError(i, f"{type(exc).__name__}: {exc}", str(row)))
    return result
