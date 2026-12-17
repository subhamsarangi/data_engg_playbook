from __future__ import annotations

from .common import ParseResult, UnsupportedLayout
from .csv_parser import parse_csv
from .layouts import CSV_LAYOUTS
from .pdf_parser import PDF_PARSERS


def parse_invoice_file(carrier: str, filename: str, data: bytes) -> ParseResult:
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext == "csv":
        layout = CSV_LAYOUTS.get(carrier)
        if not layout:
            raise UnsupportedLayout(f"no CSV layout for carrier {carrier!r}")
        return parse_csv(data, layout)
    if ext == "pdf":
        parser = PDF_PARSERS.get(carrier)
        if not parser:
            raise UnsupportedLayout(f"no PDF parser for carrier {carrier!r}")
        return parser(data)
    raise UnsupportedLayout(f"unsupported file type {ext!r}")
