"""Synthetic data generator WITH LABELLED ERRORS.

Because we know exactly which overcharges we injected, we can measure the pipeline's
recall (did the rules engine find them?) instead of eyeballing output. It also injects
messy-but-legitimate noise (mistyped tracking numbers, abbreviated addresses) to exercise
the fuzzy matcher.
"""
from __future__ import annotations

import csv
import io
import random
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from .models import ChargeType, Contract, InvoiceLine, money
from .parsing.layouts import CSV_LAYOUTS, CsvLayout
from .rules import expected_base_charge
from .storage import Store, write_json

CARRIERS = {
    "swiftfreight": {"prefix": "SF", "fmt": "csv", "rate": [2.40, 1.80, 1.40, 1.10], "fuel_cap": "0.12", "exp_mult": 1.8},
    "northstar": {"prefix": "NS", "fmt": "csv", "rate": [2.20, 1.70, 1.30, 1.00], "fuel_cap": "0.10", "exp_mult": 1.7},
    "bluehaul": {"prefix": "BH", "fmt": "pdf", "rate": [2.60, 1.90, 1.50, 1.15], "fuel_cap": "0.15", "exp_mult": 1.9},
}
BAND_LIMITS = [10, 50, 250, 100000]
CITIES = [("Chicago", "IL"), ("Dallas", "TX"), ("Denver", "CO"), ("Atlanta", "GA"), ("Seattle", "WA"),
          ("Boston", "MA"), ("Phoenix", "AZ"), ("Miami", "FL"), ("Columbus", "OH"), ("Portland", "OR")]
STREETS = ["Main", "Oak", "Maple", "Cedar", "Elm", "Pine", "Lake", "Hill", "Park", "River",
           "Sunset", "Highland", "Mill", "Church", "Spring"]
SUFFIX_LONG = {"Street": "St", "Avenue": "Ave", "Road": "Rd", "Boulevard": "Blvd", "Drive": "Dr"}
ERROR_CODES = ["RATE_MISMATCH", "SERVICE_LEVEL_MISMATCH", "WEIGHT_OVERSTATED", "FUEL_OVER_CAP", "DUPLICATE_CHARGE"]


def contract_dicts() -> list[dict]:
    out = []
    for carrier, spec in CARRIERS.items():
        for level, mult in (("standard", 1.0), ("expedited", spec["exp_mult"])):
            out.append({
                "carrier": carrier, "service_level": level, "min_charge": "8.00",
                "fuel_cap_pct": spec["fuel_cap"], "valid_from": "2026-01-01", "valid_to": "2026-12-31",
                "bands": [{"up_to_kg": lim, "rate_per_kg": round(r * mult, 4)}
                          for lim, r in zip(BAND_LIMITS, spec["rate"])],
            })
    return out


def _address(rng: random.Random, city) -> str:
    return f"{rng.randint(1, 9999)} {rng.choice(STREETS)} {rng.choice(list(SUFFIX_LONG))}, {city[0]}, {city[1]}"


def _abbreviate(addr: str, rng: random.Random) -> str:
    """Carrier systems often print 'St' for 'Street'. Matcher must cope."""
    if rng.random() < 0.5:
        for long, short in SUFFIX_LONG.items():
            addr = addr.replace(f" {long},", f" {short},")
    return addr


# ---------------------------------------------------------------- file writers
def _fmt_amount(value: Decimal, layout: CsvLayout) -> str:
    if layout.decimal_comma:
        return "$" + f"{value:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{value:.2f}"


def write_csv_invoice(layout: CsvLayout, lines: list[InvoiceLine]) -> bytes:
    c = layout.columns
    inv_service = {v: k for k, v in layout.service_map.items()}
    inv_charge = {v: k for k, v in layout.charge_map.items()}
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=layout.delimiter, lineterminator="\n")
    w.writerow([c[k] for k in ("invoice_id", "line_no", "tracking_number", "reference", "ship_date",
                               "origin", "destination", "service_level", "weight", "charge_type", "amount")])
    for l in lines:
        if layout.weight_unit == "lb":
            wt = f"{l.weight_kg / Decimal('0.45359237'):.1f}"
            wt = wt.replace(".", ",") if layout.decimal_comma else wt
        else:
            wt = f"{l.weight_kg:.3f}"
        w.writerow([l.invoice_id, l.line_no, l.tracking_number, l.reference,
                    l.ship_date.strftime(layout.date_format), l.origin, l.destination,
                    inv_service[l.service_level], wt, inv_charge[l.charge_type], _fmt_amount(l.amount, layout)])
    return buf.getvalue().encode()


def write_bluehaul_pdf(invoice_id: str, lines: list[InvoiceLine]) -> bytes:
    from reportlab.lib.pagesizes import landscape, letter
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    page = landscape(letter)
    c = canvas.Canvas(buf, pagesize=page)

    def header(y):
        c.setFont("Helvetica-Bold", 12)
        c.drawString(40, y, "BlueHaul Logistics - Freight Invoice")
        c.setFont("Helvetica", 8)
        c.drawString(40, y - 16, f"Invoice No: {invoice_id}")
        c.drawString(40, y - 28, "Ln Tracking Ref ShipDate Route Service Kg Chg Amount")
        return y - 44

    y = header(page[1] - 40)
    for l in lines:
        code = {ChargeType.BASE: "FRT", ChargeType.FUEL: "FSC", ChargeType.ACCESSORIAL: "ACC"}[l.charge_type]
        text = (f"{l.line_no} {l.tracking_number} {l.reference} {l.ship_date.isoformat()} "
                f"{l.origin} -> {l.destination} {l.service_level.upper()} {l.weight_kg:.3f} {code} {l.amount:,.2f}")
        c.setFont("Helvetica", 8)
        c.drawString(40, y, text)
        y -= 11
        if y < 50:
            c.setFont("Helvetica", 7)
            c.drawString(40, 30, "Page continues")
            c.showPage()
            y = header(page[1] - 40)
    c.save()
    return buf.getvalue()


# ------------------------------------------------------------------ generator
def generate(store: Store, *, seed: int = 42, shipments_per_carrier: int = 120,
             error_rate: float = 0.12, noise_rate: float = 0.06, lines_per_invoice: int = 40) -> dict:
    rng = random.Random(seed)
    contracts = [Contract.from_dict(d) for d in contract_dicts()]
    cmap = {(c.carrier, c.service_level): c for c in contracts}

    erp_rows, events_by_carrier, truth_errors, line_truth = [], {}, [], {}
    po = 100000
    n_lines = 0

    for carrier, spec in CARRIERS.items():
        prefix = spec["prefix"]
        fuel_cap = Decimal(spec["fuel_cap"])
        shipments = []
        events = []
        for i in range(shipments_per_carrier):
            po += 1
            ship_date = date(2026, 11, 1) + timedelta(days=rng.randint(0, 27))
            o, d = rng.sample(CITIES, 2)
            s = {
                "shipment_id": f"SH-{prefix}{i:05d}", "carrier": carrier,
                "tracking_number": f"{prefix}{rng.randint(10**9, 10**10 - 1)}",
                "reference": f"PO-{po}", "ship_date": ship_date.isoformat(),
                "origin": _address(rng, o), "destination": _address(rng, d),
                "booked_service_level": "standard" if rng.random() < 0.85 else "expedited",
                "weight_kg": str(Decimal(str(round(rng.uniform(8, 400), 1)))),
            }
            shipments.append(s)
            erp_rows.append(s)
            t0 = datetime.combine(ship_date, datetime.min.time(), tzinfo=UTC)
            events.append({"carrier": carrier, "tracking_number": s["tracking_number"], "event_type": "picked_up",
                           "occurred_at": (t0 + timedelta(hours=8)).isoformat()})
            events.append({"carrier": carrier, "tracking_number": s["tracking_number"], "event_type": "delivered",
                           "occurred_at": (t0 + timedelta(days=2, hours=15)).isoformat(),
                           "service_level": s["booked_service_level"]})
        events_by_carrier[carrier] = sorted(events, key=lambda e: e["occurred_at"])

        # ---- build invoice lines per shipment
        per_invoice: list[list[InvoiceLine]] = []
        current: list[InvoiceLine] = []
        inv_no = 1

        def invoice_id() -> str:
            return f"{prefix}-202611-{inv_no:03d}"

        for s in shipments:
            booked = s["booked_service_level"]
            weight = Decimal(s["weight_kg"])
            base_c = cmap[(carrier, booked)]
            expected = expected_base_charge(base_c, weight)
            fuel_pct = Decimal(str(round(rng.uniform(0.5, 0.9) * float(fuel_cap), 4)))
            fuel = money(expected * fuel_pct)
            billed_service, billed_weight, base_amt, fuel_amt = booked, weight, expected, fuel
            dup = False
            code = None
            overbilled = Decimal(0)

            if rng.random() < error_rate:
                options = list(ERROR_CODES)
                if booked != "standard":
                    options.remove("SERVICE_LEVEL_MISMATCH")
                code = rng.choice(options)
                if code == "RATE_MISMATCH":
                    base_amt = money(expected * Decimal(str(round(rng.uniform(1.08, 1.20), 3))))
                    overbilled = base_amt - expected
                elif code == "SERVICE_LEVEL_MISMATCH":
                    billed_service = "expedited"
                    base_amt = expected_base_charge(cmap[(carrier, "expedited")], weight)
                    overbilled = base_amt - expected
                elif code == "WEIGHT_OVERSTATED":
                    billed_weight = Decimal(str(round(float(weight) * rng.uniform(1.10, 1.25), 1)))
                    base_amt = expected_base_charge(base_c, billed_weight)
                    overbilled = base_amt - expected
                    if overbilled <= Decimal("1.00"):  # crossed into a cheaper band; not a real overcharge
                        code, billed_weight, base_amt, overbilled = None, weight, expected, Decimal(0)
                elif code == "FUEL_OVER_CAP":
                    fuel_amt = money(expected * (fuel_cap + Decimal(str(round(rng.uniform(0.04, 0.08), 3)))))
                    overbilled = fuel_amt - money(fuel_cap * expected)
                elif code == "DUPLICATE_CHARGE":
                    dup = True
                    overbilled = base_amt
                if code:
                    truth_errors.append({"carrier": carrier, "shipment_id": s["shipment_id"], "code": code,
                                         "overbilled": str(overbilled)})

            # matching noise: wrong tracking number and/or abbreviated addresses on the invoice
            trk, ref = s["tracking_number"], s["reference"]
            noisy = rng.random() < noise_rate
            if noisy:
                trk = trk[:-1]
                if rng.random() < 0.3:
                    i2 = rng.randrange(3, len(ref))
                    ref = ref[:i2] + str((int(ref[i2]) + 1) % 10) + ref[i2 + 1:]
            origin, dest = _abbreviate(s["origin"], rng), _abbreviate(s["destination"], rng)

            def mk(ln, ctype, amount):
                return InvoiceLine(carrier=carrier, invoice_id=invoice_id(), line_no=ln, tracking_number=trk,
                                   reference=ref, ship_date=date.fromisoformat(s["ship_date"]), origin=origin,
                                   destination=dest, service_level=billed_service, weight_kg=billed_weight,
                                   charge_type=ctype, amount=amount)

            base_ln = len(current) + 1
            new = [mk(base_ln, ChargeType.BASE, base_amt), mk(base_ln + 1, ChargeType.FUEL, fuel_amt)]
            if rng.random() < 0.3:
                new.append(mk(base_ln + 2, ChargeType.ACCESSORIAL, money(rng.uniform(5, 25))))
            if dup:
                new.append(mk(base_ln + len(new), ChargeType.BASE, base_amt))
            for l in new:
                line_truth[l.key] = s["shipment_id"]
            current.extend(new)
            if len(current) >= lines_per_invoice:
                per_invoice.append(current)
                current, inv_no = [], inv_no + 1
        if current:
            per_invoice.append(current)

        # ---- write invoice files
        for inv_lines in per_invoice:
            inv_id = inv_lines[0].invoice_id
            if spec["fmt"] == "csv":
                data, ext = write_csv_invoice(CSV_LAYOUTS[carrier], inv_lines), "csv"
            else:
                data, ext = write_bluehaul_pdf(inv_id, inv_lines), "pdf"
            store.write_bytes(f"bronze/invoices/{carrier}/2026-11/{inv_id}.{ext}", data)
            n_lines += len(inv_lines)

    # ERP extract (what ADF copies from Azure SQL), mock-API datasets, contracts, ground truth
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(erp_rows[0]), lineterminator="\n")
    w.writeheader()
    w.writerows(erp_rows)
    store.write_bytes("bronze/erp/shipments.csv", buf.getvalue().encode())
    for carrier, ev in events_by_carrier.items():
        write_json(store, f"bronze/mock_api/{carrier}_events.json", ev)
    write_json(store, "reference/contracts.json", contract_dicts())
    write_json(store, "ground_truth/injected_errors.json", truth_errors)
    write_json(store, "ground_truth/line_truth.json", line_truth)
    return {"shipments": len(erp_rows), "invoice_lines": n_lines, "injected_errors": len(truth_errors)}
