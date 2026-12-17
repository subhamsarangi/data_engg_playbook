from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from freight_audit.models import InvoiceLine


class UnsupportedLayout(ValueError):
    pass


@dataclass
class ParseError:
    row: int
    message: str
    raw: str = ""


@dataclass
class ParseResult:
    lines: list[InvoiceLine] = field(default_factory=list)
    errors: list[ParseError] = field(default_factory=list)


_NON_NUM = re.compile(r"[^0-9,.\-()]")


def parse_amount(raw: str, decimal_comma: bool = False) -> Decimal:
    """'$1,234.56' | '1.234,56' | '(12.50)' | '-3.00' -> Decimal."""
    s = _NON_NUM.sub("", raw.strip())
    if not s:
        raise ValueError(f"empty amount: {raw!r}")
    negative = s.startswith("(") and s.endswith(")") or s.startswith("-")
    s = s.strip("()-")
    if decimal_comma:
        s = s.replace(".", "").replace(",", ".")
    else:
        s = s.replace(",", "")
    try:
        value = Decimal(s)
    except InvalidOperation as exc:
        raise ValueError(f"bad amount: {raw!r}") from exc
    return -value if negative else value
