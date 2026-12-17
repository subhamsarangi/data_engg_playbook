"""Parquet schemas for the silver/gold layers.

Defining schemas explicitly (instead of letting a library infer them) is what
makes ADF Mapping Data Flows and Power BI happy: column names and types never
drift between runs.
"""
import pyarrow as pa

INVOICE_LINE_SCHEMA = pa.schema(
    [
        ("carrier", pa.string()),
        ("invoice_id", pa.string()),
        ("line_no", pa.int32()),
        ("tracking_number", pa.string()),
        ("reference", pa.string()),
        ("ship_date", pa.date32()),
        ("origin", pa.string()),
        ("destination", pa.string()),
        ("service_level", pa.string()),
        ("weight_kg", pa.decimal128(10, 3)),
        ("charge_type", pa.string()),
        ("amount", pa.decimal128(12, 2)),
        ("currency", pa.string()),
    ]
)

SHIPMENT_SCHEMA = pa.schema(
    [
        ("shipment_id", pa.string()),
        ("carrier", pa.string()),
        ("tracking_number", pa.string()),
        ("reference", pa.string()),
        ("ship_date", pa.date32()),
        ("origin", pa.string()),
        ("destination", pa.string()),
        ("booked_service_level", pa.string()),
        ("weight_kg", pa.decimal128(10, 3)),
        ("delivered_at", pa.timestamp("us", tz="UTC")),
        ("actual_service_level", pa.string()),
    ]
)

FINDING_SCHEMA = pa.schema(
    [
        ("finding_id", pa.string()),
        ("code", pa.string()),
        ("severity", pa.string()),
        ("carrier", pa.string()),
        ("invoice_id", pa.string()),
        ("line_no", pa.int32()),
        ("tracking_number", pa.string()),
        ("shipment_id", pa.string()),
        ("billed", pa.decimal128(12, 2)),
        ("expected", pa.decimal128(12, 2)),
        ("recoverable", pa.decimal128(12, 2)),
        ("explanation", pa.string()),
    ]
)

MATCH_SCHEMA = pa.schema(
    [
        ("line_key", pa.string()),
        ("shipment_id", pa.string()),
        ("score", pa.float64()),
        ("method", pa.string()),
        ("status", pa.string()),
    ]
)
