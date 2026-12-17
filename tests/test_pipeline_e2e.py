"""End-to-end on synthetic data with injected, labelled errors."""
import csv
import io
import json
from decimal import Decimal as D

import pytest

from freight_audit import pipeline
from freight_audit.carrier_api.client import CarrierClient
from freight_audit.storage import read_json, read_parquet
from freight_audit.synthetic import CARRIERS, generate
from mock_carrier_api.server import MockCarrierServer

pytest.importorskip("reportlab")


@pytest.fixture
def lake(store):
    generate(store, seed=7, shipments_per_carrier=80, error_rate=0.15)
    return store


def run_all(store, run_id="t1"):
    for p in store.list("bronze/invoices/"):
        pipeline.parse_blob(store, p)
    datasets = {c: read_json(store, f"bronze/mock_api/{c}_events.json") for c in CARRIERS}
    events = []
    with MockCarrierServer(datasets, throttle_every=3, max_page=50) as srv:
        for c in CARRIERS:
            cl = CarrierClient(f"{srv.base_url}/{c}", f"{c}-key", f"{c}-secret", sleep=lambda s: None)
            cursor, idx = None, 0
            while True:
                r = pipeline.fetch_and_store_page(store, cl, carrier=c, run_id=run_id,
                                                  since="2026-01-01T00:00:00+00:00",
                                                  until="2027-01-01T00:00:00+00:00", cursor=cursor, page_index=idx)
                if r["status"] == "rate_limited":
                    continue  # (Azure: durable timer)
                idx, cursor = idx + 1, r["next_cursor"]
                if cursor is None:
                    break
    for p in store.list("bronze/carrier_events/"):
        events += json.loads(store.read_bytes(p))
    erp = list(csv.DictReader(io.StringIO(store.read_bytes("bronze/erp/shipments.csv").decode())))
    pipeline.write_shipments(store, pipeline.build_shipments(erp, events))
    return pipeline.match_and_validate(store, run_id)


def test_all_formats_parse_without_rejects(lake):
    for p in lake.list("bronze/invoices/"):
        r = pipeline.parse_blob(lake, p)
        assert r["rejects"] == 0 and r["lines"] > 0, p


def test_pipeline_finds_injected_errors_without_false_disputes(lake):
    summary = run_all(lake)
    findings = read_parquet(lake, summary["output"])
    truth = read_json(lake, "ground_truth/injected_errors.json")
    assert truth, "generator should inject errors"

    found = {(f["shipment_id"], f["code"]): f for f in findings if f["severity"] == "dispute"}
    missed = [t for t in truth if (t["shipment_id"], t["code"]) not in found]
    # Recall: a few can legitimately land in "review" if fuzzy matching was ambiguous.
    assert len(missed) <= max(1, int(0.1 * len(truth))), f"missed: {missed}"

    # Precision: every dispute we raise must correspond to an injected error.
    injected = {(t["shipment_id"], t["code"]) for t in truth}
    false_positives = [k for k in found if k not in injected]
    assert not false_positives, false_positives

    # Recovered dollars match what was injected for the ones we found.
    for t in truth:
        f = found.get((t["shipment_id"], t["code"]))
        if f:
            assert f["recoverable"] == D(t["overbilled"]), (t, f["recoverable"])


def test_fuzzy_matching_accuracy_on_noisy_lines(lake):
    run_all(lake)
    matches = read_parquet(lake, "gold/line_matches/run=t1/matches.parquet")
    truth = read_json(lake, "ground_truth/line_truth.json")
    auto = [m for m in matches if m["status"] == "matched"]
    wrong = [m for m in auto if truth[m["line_key"]] != m["shipment_id"]]
    assert not wrong, "an auto-match must never point at the wrong shipment"
    assert len(auto) / len(matches) > 0.95


def test_pipeline_is_idempotent(lake):
    a = run_all(lake)
    first = {p: lake.read_bytes(p) for p in lake.list("gold/")}
    b = run_all(lake)
    assert a == b
    assert first == {p: lake.read_bytes(p) for p in lake.list("gold/")}  # byte-identical gold
