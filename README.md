# Freight Invoice Audit Pipeline (ADF + Python Azure Functions)

Matches every carrier invoice line to a shipment and a contract, then flags overbilling.
ADF orchestrates and moves bulk data; Python Functions handle what ADF connectors and
transformations can't (PDF parsing, signed/paginated APIs, fuzzy matching, contract rules).

## Run it locally (no Azure needed)

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
pytest                                   # 54 tests
python scripts/run_local_pipeline.py     # whole pipeline on synthetic data, scored vs injected errors
```

## Architecture

```
SFTP/Blob invoices ──ADF Copy──► bronze/invoices ──ADF ForEach──► parse_invoice (Function) ──► silver/invoice_lines
Carrier APIs ◄─HMAC─ fetch_page_activity ◄─ Durable orchestrator ◄─ start (ADF Web + poll) ──► bronze/carrier_events
ERP + events ──ADF Mapping Data Flow──► silver/shipments
silver ──► match_and_validate (Function) ──► gold/findings, gold/line_matches ──► notify_disputes ──► Power BI
```

| Piece | Where | Why not ADF alone |
|---|---|---|
| `freight_audit/parsing/` | `parse_invoice` | PDFs, per-carrier layouts as data |
| `freight_audit/carrier_api/` + `blueprints/carrier_events.py` | Durable Function | HMAC signing, cursor pagination, 429s |
| `freight_audit/matching.py` | `match_and_validate` | fuzzy matching (rapidfuzz) |
| `freight_audit/rules.py` | `match_and_validate` | tiered rates, surcharge caps, duplicates |
| `freight_audit/notify.py` | `notify_disputes` | evidence summary to Teams |

## Layout

```
function_app.py            entry point (v2 model, DFApp)
blueprints/                thin triggers: parse_invoice, carrier_events (durable), match_validate, notify
freight_audit/             all logic; no Azure imports except storage.py's AzureBlobStore
mock_carrier_api/          signed, paginated, throttled fake carrier API
freight_audit/synthetic.py data generator with LABELLED injected errors
tests/                     rules, parsing, matching, signing/client, orchestration, e2e, idempotency
cloud_setup/               numbered .txt checklists for everything done in the Azure portal
```

## Concepts to study as you read the code

1. **Thin triggers, fat core.** Blueprints only parse HTTP and call `pipeline.py`.
2. **Durable determinism.** `carrier_api/orchestration.py` header lists the replay rules; the
   test in `tests/test_orchestration.py` drives the generator by hand with a fake context.
3. **Fan-out across carriers, sequential within.** Cursor pagination can't be parallelized.
4. **429 vs 5xx.** 5xx retried in the client; 429 surfaces to the orchestrator as a durable timer.
5. **Idempotency everywhere.** Content-hash output paths, deterministic finding IDs, instance ID
   from `run_date`, watermark committed last, notification marker blob.
6. **Managed identity, no secrets in code.** `AzureBlobStore` uses `DefaultAzureCredential`;
   secrets arrive as Key Vault references in App Settings.
7. **Money is Decimal.** One root-cause finding per base line so recoveries aren't double counted.
8. **Measure, don't eyeball.** The generator injects labelled errors; the e2e test asserts recall,
   precision, exact recovered dollars and byte-identical reruns.

## Run the Functions locally with Core Tools

```bash
cp local.settings.json.example local.settings.json
azurite &                                   # storage emulator for Durable state
python scripts/run_local_pipeline.py        # creates ./.local_lake data
python -m mock_carrier_api.server --lake .local_lake --port 8081 &
func start
curl -X POST localhost:7071/api/parse_invoice -H 'Content-Type: application/json' \
  -d '{"blob_path":"bronze/invoices/swiftfreight/2026-11/SF-202611-001.csv"}'
curl -X POST localhost:7071/api/events/start -H 'Content-Type: application/json' \
  -d '{"run_date":"2026-12-16","carriers":["swiftfreight","northstar","bluehaul"]}'
```
(The window defaults to the day before `run_date`; synthetic events are in Nov 2026, so use a
`run_date` of 2026-11-29 or later with a watermark file set, or tweak `since` in `start_fetch_events`.)

## Exercises

- Add a 4th carrier (CSV layout + test) and a second PDF layout.
- Implement the accessorial rule (allowed codes per contract).
- Use `ctx.continue_as_new` after N pages to keep orchestration history small.
- Swap `extract_text_lines` for Azure AI Document Intelligence behind the same interface.
- Parse the messy Excel rate cards into `contracts.json` with a new Function.
- Persist `billed_history` in gold so cross-invoice duplicates are caught every run.
- Add an Application Insights custom metric for rejects per carrier.

## Cloud
Follow `cloud_setup/00_READ_ME_FIRST.txt` when you're ready.
