"""Durable Functions: HMAC-signed, cursor-paginated, rate-limited carrier API extraction."""
import logging
from datetime import datetime, timedelta

import azure.durable_functions as df
import azure.functions as func

from freight_audit import config
from freight_audit.carrier_api.client import CarrierClient
from freight_audit.carrier_api.orchestration import carrier_pages_flow, fan_out_flow
from freight_audit.pipeline import (
    commit_watermark,
    fetch_and_store_page,
    read_watermark,
)
from freight_audit.storage import get_store

bp = df.Blueprint()

# Retry for *unexpected* activity failures (the client already retries 5xx internally).
RETRY = df.RetryOptions(first_retry_interval_in_milliseconds=5000, max_number_of_attempts=3)


# ---- HTTP starter (this is what ADF calls) --------------------------------------------
@bp.route(route="events/start", methods=["POST"], auth_level=func.AuthLevel.FUNCTION)
@bp.durable_client_input(client_name="client")
async def start_fetch_events(req: func.HttpRequest, client):
    """POST {"run_date": "2026-12-16", "carriers": ["swiftfreight", ...]}

    IDEMPOTENT START: the instance id is derived from run_date. If ADF retries/re-runs the
    pipeline for the same date we return the EXISTING instance instead of starting a duplicate.
    The window [since, until) is also derived from run_date and the stored watermark, so
    the orchestrator input stays deterministic.
    """
    body = req.get_json()
    run_date = body["run_date"]
    instance_id = f"fetch-events-{run_date}"

    existing = await client.get_status(instance_id)
    if existing and existing.runtime_status in (
        df.OrchestrationRuntimeStatus.Running,
        df.OrchestrationRuntimeStatus.Pending,
        df.OrchestrationRuntimeStatus.Completed,
    ):
        return client.create_check_status_response(req, instance_id)

    until = f"{run_date}T00:00:00+00:00"
    default_since = (datetime.fromisoformat(until) - timedelta(days=1)).isoformat()
    since = read_watermark(get_store(), default_since)
    await client.start_new(
        "fetch_events_orchestrator",
        instance_id,
        {"run_id": run_date, "carriers": body["carriers"], "since": since, "until": until},
    )
    logging.info("started %s window %s -> %s", instance_id, since, until)
    return client.create_check_status_response(req, instance_id)


# ---- orchestrators: thin wrappers around the testable generators -----------------------
@bp.orchestration_trigger(context_name="context")
def fetch_events_orchestrator(context: df.DurableOrchestrationContext):
    return (yield from fan_out_flow(context))


@bp.orchestration_trigger(context_name="context")
def fetch_carrier_orchestrator(context: df.DurableOrchestrationContext):
    return (yield from carrier_pages_flow(context, retry_options=RETRY))


# ---- activities: ALL the I/O lives here ---------------------------------------------------
@bp.activity_trigger(input_name="payload")
def fetch_page_activity(payload: dict) -> dict:
    carrier = payload["carrier"]
    key, secret = config.carrier_credentials(carrier)
    client = CarrierClient(config.carrier_base_url(carrier), key, secret)
    return fetch_and_store_page(
        get_store(), client, carrier=carrier, run_id=payload["run_id"],
        since=payload["since"], until=payload["until"],
        cursor=payload.get("cursor"), page_index=payload["page_index"],
    )


@bp.activity_trigger(input_name="payload")
def commit_watermark_activity(payload: dict) -> None:
    commit_watermark(get_store(), payload["until"])
