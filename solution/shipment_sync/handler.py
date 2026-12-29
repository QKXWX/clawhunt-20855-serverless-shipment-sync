"""Public entry points for the shipment_sync reference implementation."""

from __future__ import annotations

from typing import Any

from .service import ShipmentSyncService


def handler(event: Any, context: Any = None) -> dict[str, Any]:
    """Process one SQS-style batch of carrier callbacks."""

    return ShipmentSyncService(context).handle_batch(event)


def reconcile(event: Any, context: Any = None) -> dict[str, Any]:
    """Read every carrier tracking page and summarise the statuses."""

    return ShipmentSyncService(context).reconcile(event)
