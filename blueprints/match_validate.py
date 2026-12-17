import json
import logging

import azure.functions as func

from freight_audit.pipeline import match_and_validate
from freight_audit.storage import get_store

bp = func.Blueprint()


@bp.route(route="match_and_validate", methods=["POST"], auth_level=func.AuthLevel.FUNCTION)
def match_and_validate_fn(req: func.HttpRequest) -> func.HttpResponse:
    """POST {"run_id": "2026-12-16"} -> reads silver, writes gold, returns a summary.

    Synchronous on purpose: ADF's Azure Function activity gives up after ~230 s. At 20k
    invoices/month this finishes in seconds; if it ever grows, convert to the Durable
    start-and-poll pattern used for carrier events."""
    try:
        run_id = req.get_json()["run_id"]
    except (ValueError, KeyError):
        return func.HttpResponse(json.dumps({"error": "body must be JSON with 'run_id'"}),
                                 status_code=400, mimetype="application/json")
    result = match_and_validate(get_store(), run_id)
    logging.info("run %s: %s findings", run_id, result["findings"])
    return func.HttpResponse(json.dumps(result), mimetype="application/json")
