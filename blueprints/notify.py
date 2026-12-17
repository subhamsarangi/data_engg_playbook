import json
import logging
import os

import azure.functions as func

from freight_audit.notify import post_webhook, summarize, to_markdown, to_teams_payload
from freight_audit.storage import get_store, read_parquet, write_json

bp = func.Blueprint()


@bp.route(route="notify_disputes", methods=["POST"], auth_level=func.AuthLevel.FUNCTION)
def notify_disputes(req: func.HttpRequest) -> func.HttpResponse:
    """POST {"run_id": "...", "force": false}. Sends at most ONE notification per run_id
    (marker blob), so ADF retries never spam finance."""
    body = req.get_json()
    run_id, force = body["run_id"], bool(body.get("force"))
    store = get_store()
    marker = f"gold/notifications/run={run_id}.json"
    if store.exists(marker) and not force:
        return func.HttpResponse(json.dumps({"status": "already_sent", "run_id": run_id}),
                                 mimetype="application/json")

    findings = read_parquet(store, f"gold/findings/run={run_id}/findings.parquet")
    summary = summarize(findings)
    webhook = os.environ.get("TEAMS_WEBHOOK_URL", "")
    status = "dry_run"
    if webhook and summary["dispute_count"] > 0:
        post_webhook(webhook, to_teams_payload(run_id, summary))
        status = "sent"
    write_json(store, marker, {"status": status, "disputes": summary["dispute_count"]})
    logging.info("notify %s: %s", run_id, status)
    return func.HttpResponse(json.dumps({"status": status, "disputes": summary["dispute_count"],
                                         "preview": to_markdown(run_id, summary)}),
                             mimetype="application/json")
