"""Protocol constants for the shipment_sync reference implementation."""

from __future__ import annotations

# Demo/test only: published with the exercise, never use in production.
DEFAULT_SIGNING_SECRET = "shipment-sync-demo-signing-secret"

SIGNATURE_FIELDS = (
    "event_id",
    "provider_event_id",
    "tracking_no",
    "carrier_code",
    "status",
    "occurred_at",
)
REQUIRED_FIELDS = SIGNATURE_FIELDS

ALLOWED_STATUSES = frozenset(
    {"in_transit", "out_for_delivery", "delivered", "exception"}
)

DEFAULT_PAGE_SIZE = 50
MIN_PAGE_SIZE = 1
MAX_PAGE_SIZE = 100

# Failure codes reported in batchItemFailures / permanentItemFailures.
INVALID_BODY = "invalid_body"
INVALID_FIELD = "invalid_field"
INVALID_SIGNATURE = "invalid_signature"
UNKNOWN_STATUS = "unknown_status"
INVALID_OCCURRED_AT = "invalid_occurred_at"
INVALID_SIGNING_SECRET = "invalid_signing_secret"
ORDERS_UNAVAILABLE = "orders_unavailable"
ORDERS_RATE_LIMITED = "orders_rate_limited"
ORDERS_SERVER_ERROR = "orders_server_error"
ORDERS_TRANSPORT_ERROR = "orders_transport_error"
ORDERS_MALFORMED_RESPONSE = "orders_malformed_response"
ORDERS_MISSING_ENTRY_ID = "orders_missing_entry_id"
ORDERS_REJECTED = "orders_rejected"
