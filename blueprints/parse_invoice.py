import json
import logging

import azure.functions as func

from freight_audit.parsing.common import UnsupportedLayout
from freight_audit.pipeline import parse_blob
from freight_audit.storage import get_store

bp = func.Blueprint()


def _json(body: dict, status: int = 200) -> func.HttpResponse:
    # ADF's Azure Function activity requires the response to be a JSON *object* (not an array).
    return func.HttpResponse(json.dumps(body), status_code=status, mimetype="application/json")


@bp.route(route="parse_invoice", methods=["POST"], auth_level=func.AuthLevel.FUNCTION)
def parse_invoice(req: func.HttpRequest) -> func.HttpResponse:
    """POST {"blob_path": "bronze/invoices/<carrier>/<yyyy-mm>/<file>", "carrier": optional}"""
    try:
        body = req.get_json()
        blob_path = body["blob_path"]
    except (ValueError, KeyError):
        return _json({"error": "body must be JSON with 'blob_path'"}, 400)
    try:
        result = parse_blob(get_store(), blob_path, body.get("carrier"))
    except UnsupportedLayout as exc:
        # 4xx = "your input is wrong", ADF should not blindly retry it
        return _json({"error": str(exc)}, 422)
    logging.info("parsed %s -> %s lines, %s rejects", blob_path, result["lines"], result["rejects"])
    return _json(result)
