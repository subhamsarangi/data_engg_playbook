"""Run the WHOLE pipeline locally, no Azure needed:

  generate synthetic data -> parse invoices -> pull carrier events from the mock API
  -> build shipments (stand-in for the ADF Data Flow) -> match + validate -> gold
  -> score against the injected ground truth -> print the finance summary

    python scripts/run_local_pipeline.py --lake .local_lake --shipments 120
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import csv
import io

from freight_audit import pipeline
from freight_audit.carrier_api.client import CarrierClient
from freight_audit.notify import summarize, to_markdown
from freight_audit.storage import LocalStore, read_json, read_parquet
from freight_audit.synthetic import CARRIERS, generate
from mock_carrier_api.server import MockCarrierServer


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lake", default=".local_lake")
    ap.add_argument("--shipments", type=int, default=120)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--run-id", default="2026-12-01")
    a = ap.parse_args()
    store = LocalStore(a.lake)

    print("1. generating synthetic data ...", generate(store, seed=a.seed, shipments_per_carrier=a.shipments))

    print("2. parsing invoices (ADF ForEach -> parse_invoice Function) ...")
    for path in store.list("bronze/invoices/"):
        r = pipeline.parse_blob(store, path)
        print(f"   {path}: {r['lines']} lines, {r['rejects']} rejects")

    print("3. pulling carrier events from the mock API (Durable Function in Azure) ...")
    datasets = {c: read_json(store, f"bronze/mock_api/{c}_events.json") for c in CARRIERS}
    since, until = "2026-01-01T00:00:00+00:00", "2027-01-01T00:00:00+00:00"
    all_events = []
    with MockCarrierServer(datasets, throttle_every=4, max_page=100) as srv:
        for carrier in CARRIERS:
            client = CarrierClient(f"{srv.base_url}/{carrier}", f"{carrier}-key", f"{carrier}-secret")
            cursor, idx = None, 0
            while True:
                res = pipeline.fetch_and_store_page(store, client, carrier=carrier, run_id=a.run_id,
                                                    since=since, until=until, cursor=cursor, page_index=idx)
                if res["status"] == "rate_limited":  # in Azure: a durable timer
                    time.sleep(res["retry_after"])
                    continue
                idx += 1
                cursor = res["next_cursor"]
                if cursor is None:
                    break
            print(f"   {carrier}: {idx} pages")
        print(f"   (mock API served {srv.request_count} requests, throttled {srv.rate_limited})")
    for p in store.list("bronze/carrier_events/"):
        all_events.extend(json.loads(store.read_bytes(p)))

    print("4. building silver/shipments (ADF Mapping Data Flow in Azure) ...")
    erp = list(csv.DictReader(io.StringIO(store.read_bytes("bronze/erp/shipments.csv").decode())))
    pipeline.write_shipments(store, pipeline.build_shipments(erp, all_events))

    print("5. match + validate -> gold ...")
    summary = pipeline.match_and_validate(store, a.run_id)
    print("  ", summary)

    findings = read_parquet(store, summary["output"])
    truth = read_json(store, "ground_truth/injected_errors.json")
    found = {(f["shipment_id"], f["code"]) for f in findings}
    hit = [t for t in truth if (t["shipment_id"], t["code"]) in found]
    print(f"6. recall vs injected errors: {len(hit)}/{len(truth)}")
    print()
    print(to_markdown(a.run_id, summarize(findings)))


if __name__ == "__main__":
    main()
