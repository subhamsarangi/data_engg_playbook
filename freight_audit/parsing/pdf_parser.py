"""PDF invoice parsing with pdfplumber (text-based PDFs with a fixed layout).

For scanned/image PDFs or highly variable layouts, swap `extract_text_lines` for Azure
AI Document Intelligence (the prebuilt "invoice" or a custom model). Everything after
text extraction stays the same, which is why extraction is its own function.
"""
from __future__ import annotations

import io
import re
from datetime import datetime
from decimal import Decimal

import pdfplumber

from freight_audit.models import ChargeType, InvoiceLine, money

from .common import ParseError, ParseResult, parse_amount


def extract_text_lines(data: bytes) -> list[str]:
    lines: list[str] = []
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for page in pdf.pages:
            lines.extend((page.extract_text() or "").splitlines())
    return lines


_INVOICE_NO = re.compile(r"Invoice No:\s*(?P<id>\S+)")
_BLUEHAUL_ROW = re.compile(
    r"^(?P<line>\d+)\s+(?P<trk>[A-Z0-9]+)\s+(?P<ref>\S+)\s+(?P<date>\d{4}-\d{2}-\d{2})\s+"
    r"(?P<orig>.+?)\s+->\s+(?P<dest>.+?)\s+(?P<svc>STANDARD|EXPEDITED)\s+"
    r"(?P<wt>[\d.]+)\s+(?P<ctype>FRT|FSC|ACC)\s+(?P<amt>-?[\d,]+\.\d{2})$"
)
_CHARGE = {"FRT": ChargeType.BASE, "FSC": ChargeType.FUEL, "ACC": ChargeType.ACCESSORIAL}


def parse_bluehaul(data: bytes) -> ParseResult:
    result = ParseResult()
    text_lines = extract_text_lines(data)
    invoice_id = None
    for raw in text_lines:
        m = _INVOICE_NO.search(raw)
        if m:
            invoice_id = m.group("id")
            break
    if not invoice_id:
        result.errors.append(ParseError(0, "invoice number not found"))
        return result

    for i, raw in enumerate(text_lines, start=1):
        raw = raw.strip()
        m = _BLUEHAUL_ROW.match(raw)
        if m:
            result.lines.append(
                InvoiceLine(
                    carrier="bluehaul",
                    invoice_id=invoice_id,
                    line_no=int(m["line"]),
                    tracking_number=m["trk"],
                    reference=m["ref"],
                    ship_date=datetime.strptime(m["date"], "%Y-%m-%d").date(),
                    origin=m["orig"],
                    destination=m["dest"],
                    service_level=m["svc"].lower(),
                    weight_kg=Decimal(m["wt"]).quantize(Decimal("0.001")),
                    charge_type=_CHARGE[m["ctype"]],
                    amount=money(parse_amount(m["amt"])),
                )
            )
        elif re.match(r"^\d+\s+[A-Z0-9]{6,}\s", raw):
            # looks like a data row but didn't match -> don't silently drop it
            result.errors.append(ParseError(i, "row did not match layout", raw))
    return result


PDF_PARSERS = {"bluehaul": parse_bluehaul}
