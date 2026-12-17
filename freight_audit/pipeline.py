"""Service layer: the real work behind each Function. Triggers stay thin; this is what
gets unit/integration tested and what the local runner calls directly."""
from __future__ import annotations

import hashlib
from collections import Counter
from datetime import date, datetime
from decimal import Decimal

from . import schemas
from .carrier_api.client import CarrierClient, RateLimited
from .matching import match_lines
from .models import Contract, InvoiceLine, Shipment
from .parsing.common import UnsupportedLayout
from .parsing.registry import parse_invoice_file
from .rules import validate_batch
from .storage import Store, read_json, read_parquet_dir, write_json, write_parquet


# ---------------------------------------------------------------- parse_invoice
def carrier_from_path(blob_path: str) -> str:
    """bronze/invoices/<carrier>/<anything>/<file> -> <carrier>"""
    parts = blob_path.split("/")
    if len(parts) >= 4 and parts[1] == "invoices":
        return parts[2]
    raise UnsupportedLayout(f"cannot infer carrier from path {blob_path!r}")


def _line_record(l: InvoiceLine) -> dict:
    return {
        "carrier": l.carrier, "invoice_id": l.invoice_id, "line_no": l.line_no,
        "tracking_number": l.tracking_number, "reference": l.reference, "ship_date": l.ship_date,
        "origin": l.origin, "destination": l.destination, "service_level": l.service_level,
        "weight_kg": l.weight_kg, "charge_type": l.charge_type.value, "amount": l.amount,
        "currency": l.currency,
    }


def parse_blob(store: Store, blob_path: str, carrier: str | None = None) -> dict:
    """IDEMPOTENT: output path is derived from the *content hash* of the input, so running
    this twice (ADF retry, manual rerun) overwrites the same file with the same bytes."""
    carrier = carrier or carrier_from_path(blob_path)
    data = store.read_bytes(blob_path)
    digest = hashlib.sha256(data).hexdigest()[:16]
    result = parse_invoice_file(carrier, blob_path.rsplit("/", 1)[-1], data)

    out = f"silver/invoice_lines/carrier={carrier}/{digest}.parquet"
    write_parquet(store, out, [_line_record(l) for l in result.lines], schemas.INVOICE_LINE_SCHEMA)

    rejects_out = None
    if result.errors:
        rejects_out = f"silver/invoice_rejects/carrier={carrier}/{digest}.json"
        write_json(store, rejects_out, [e.__dict__ for e in result.errors])

    return {
        "blob_path": blob_path, "carrier": carrier, "sha256": digest,
        "lines": len(result.lines), "rejects": len(result.errors),
        "output": out, "rejects_output": rejects_out,
    }


# ----------------------------------------------------------- carrier events
def fetch_and_store_page(store: Store, client: CarrierClient, *, carrier: str, run_id: str,
                         since: str, until: str, cursor: str | None, page_index: int) -> dict:
    """The body of fetch_page_activity. Returns a small JSON-able status dict (Durable
    stores activity results in history, so never return the event payload itself).
    Idempotent: the page path is fixed by (carrier, run_id, page_index)."""
    try:
        page = client.fetch_page(since=since, until=until, cursor=cursor)
    except RateLimited as rl:
        return {"status": "rate_limited", "retry_after": rl.retry_after}
    path = f"bronze/carrier_events/{carrier}/run={run_id}/page_{page_index:05d}.json"
    write_json(store, path, page.events)
    return {"status": "ok", "event_count": len(page.events), "next_cursor": page.next_cursor, "path": path}


WATERMARK_PATH = "state/events_watermark.json"


def read_watermark(store: Store, default: str) -> str:
    return read_json(store, WATERMARK_PATH)["until"] if store.exists(WATERMARK_PATH) else default


def commit_watermark(store: Store, until: str) -> None:
    write_json(store, WATERMARK_PATH, {"until": until})


# ------------------------------------- shipments (stand-in for the ADF Data Flow)
def build_shipments(erp_rows: list[dict], events: list[dict]) -> list[Shipment]:
    """In Azure this join is an ADF Mapping Data Flow (see cloud_setup/09). This Python
    version exists so the whole pipeline is runnable locally."""
    delivered = {}
    for e in events:
        if e["event_type"] == "delivered":
            delivered[(e["carrier"], e["tracking_number"])] = e
    out = []
    for r in erp_rows:
        ev = delivered.get((r["carrier"], r["tracking_number"]))
        out.append(
            Shipment(
                shipment_id=r["shipment_id"], carrier=r["carrier"],
                tracking_number=r["tracking_number"], reference=r["reference"],
                ship_date=date.fromisoformat(r["ship_date"]), origin=r["origin"],
                destination=r["destination"], booked_service_level=r["booked_service_level"],
                weight_kg=Decimal(r["weight_kg"]),
                delivered_at=datetime.fromisoformat(ev["occurred_at"]) if ev else None,
                actual_service_level=ev.get("service_level") if ev else None,
            )
        )
    return out


def write_shipments(store: Store, shipments: list[Shipment]) -> str:
    path = "silver/shipments/shipments.parquet"
    rows = [s.__dict__ for s in shipments]
    write_parquet(store, path, rows, schemas.SHIPMENT_SCHEMA)
    return path


# ---------------------------------------------------------- match_and_validate
def _line_from_record(r: dict) -> InvoiceLine:
    from .models import ChargeType

    return InvoiceLine(**{**r, "charge_type": ChargeType(r["charge_type"])})


def match_and_validate(store: Store, run_id: str) -> dict:
    """Read silver, match, validate, write gold. IDEMPOTENT: output path is keyed by
    run_id and finding_ids are deterministic, so a rerun replaces identical files."""
    lines = [_line_from_record(r) for r in read_parquet_dir(store, "silver/invoice_lines/")]
    shipments = [Shipment(**r) for r in read_parquet_dir(store, "silver/shipments/")]
    contracts = [Contract.from_dict(c) for c in read_json(store, "reference/contracts.json")]

    matches = match_lines(lines, shipments)
    findings = validate_batch(lines, matches, {s.shipment_id: s for s in shipments}, contracts)

    write_parquet(store, f"gold/line_matches/run={run_id}/matches.parquet",
                  [m.__dict__ for m in matches.values()], schemas.MATCH_SCHEMA)
    write_parquet(store, f"gold/findings/run={run_id}/findings.parquet",
                  [f.__dict__ for f in findings], schemas.FINDING_SCHEMA)

    by_code = Counter(f.code for f in findings)
    return {
        "run_id": run_id, "lines": len(lines), "shipments": len(shipments),
        "findings": len(findings), "by_code": dict(by_code),
        "recoverable_total": str(sum((f.recoverable for f in findings), Decimal(0))),
        "output": f"gold/findings/run={run_id}/findings.parquet",
    }
