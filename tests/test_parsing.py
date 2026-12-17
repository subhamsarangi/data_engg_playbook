from decimal import Decimal as D

import pytest

from freight_audit.parsing.common import UnsupportedLayout, parse_amount
from freight_audit.parsing.csv_parser import parse_csv
from freight_audit.parsing.layouts import NORTHSTAR, SWIFTFREIGHT
from freight_audit.parsing.registry import parse_invoice_file


@pytest.mark.parametrize("raw,comma,expected", [
    ("1234.56", False, "1234.56"), ("$1,234.56", False, "1234.56"), ("1.234,56", True, "1234.56"),
    ("$1.234,56", True, "1234.56"), ("(12.50)", False, "-12.50"), ("-3.00", False, "-3.00"),
])
def test_parse_amount(raw, comma, expected):
    assert parse_amount(raw, comma) == D(expected)


def test_parse_amount_rejects_garbage():
    with pytest.raises(ValueError):
        parse_amount("n/a")


SF = ("InvoiceNo,Line,Tracking,CustRef,ShipDate,Origin,Dest,Service,WeightKg,ChargeCode,Amount\n"
      "SF-1,1,SF123,PO-9,2026-11-03,\"1 Main St, Chicago, IL\",\"2 Oak Ave, Dallas, TX\",EXP,12.500,FRT,45.10\n"
      "SF-1,2,SF123,PO-9,2026-11-03,\"1 Main St, Chicago, IL\",\"2 Oak Ave, Dallas, TX\",EXP,12.500,FSC,5.00\n"
      "SF-1,3,SF123,PO-9,not-a-date,x,y,STD,1,FRT,1.00\n"
      "SF-1,4,SF123,PO-9,2026-11-03,x,y,WARP,1,FRT,1.00\n")


def test_csv_parses_good_rows_and_quarantines_bad_ones():
    r = parse_csv(SF.encode(), SWIFTFREIGHT)
    assert [l.line_no for l in r.lines] == [1, 2]
    assert r.lines[0].service_level == "expedited" and r.lines[0].amount == D("45.10")
    assert [e.row for e in r.errors] == [4, 5]  # file rows (header is row 1)


def test_csv_missing_columns_is_one_clear_error():
    r = parse_csv(b"a,b\n1,2\n", SWIFTFREIGHT)
    assert not r.lines and "missing columns" in r.errors[0].message


def test_northstar_semicolons_decimal_comma_dates_and_pounds_to_kg():
    csv_text = ("InvoiceRef;LineNo;ConsignmentNo;CustomerRef;Date;From;To;Product;WeightLb;Type;Total\n"
                "NS-1;1;NS9;PO-2;03/11/2026;A;B;Express;100,0;Freight;$1.234,56\n")
    l = parse_csv(csv_text.encode(), NORTHSTAR).lines[0]
    assert l.ship_date.isoformat() == "2026-11-03" and l.amount == D("1234.56")
    assert l.weight_kg == D("45.359") and l.service_level == "expedited"


def test_bom_is_tolerated():
    assert len(parse_csv(b"\xef\xbb\xbf" + SF.encode(), SWIFTFREIGHT).lines) == 2


def test_registry_rejects_unknown_carrier_and_type():
    with pytest.raises(UnsupportedLayout):
        parse_invoice_file("nobody", "x.csv", b"")
    with pytest.raises(UnsupportedLayout):
        parse_invoice_file("swiftfreight", "x.xlsx", b"")
