"""Entry point (Azure Functions Python v2 programming model).

Functions are declared with decorators inside Blueprints and registered here. DFApp is
FunctionApp + Durable Functions support."""
import azure.durable_functions as df
import azure.functions as func

from blueprints.carrier_events import bp as carrier_events_bp
from blueprints.match_validate import bp as match_validate_bp
from blueprints.notify import bp as notify_bp
from blueprints.parse_invoice import bp as parse_invoice_bp

app = df.DFApp(http_auth_level=func.AuthLevel.FUNCTION)
app.register_functions(parse_invoice_bp)
app.register_functions(carrier_events_bp)
app.register_functions(match_validate_bp)
app.register_functions(notify_bp)
