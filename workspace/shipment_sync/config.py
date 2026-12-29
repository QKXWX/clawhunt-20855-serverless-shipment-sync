"""Configuration shared by the shipment_sync workspace.

The signing secret in this file is a public demo/test value. It must never be
used for production traffic.
"""

from __future__ import annotations

# Demo/test only: this value is published with the exercise.
DEFAULT_SIGNING_SECRET = "shipment-sync-demo-signing-secret"

ALLOWED_STATUSES = (
    "in_transit",
    "out_for_delivery",
    "delivered",
    "exception",
)

DEFAULT_PAGE_SIZE = 50
MIN_PAGE_SIZE = 1
MAX_PAGE_SIZE = 100
