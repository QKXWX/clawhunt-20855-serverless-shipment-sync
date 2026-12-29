"""Legacy shipment callback handler (integration work in progress).

Known gaps versus ``task.md`` (do not treat this behaviour as the spec):

* provider signatures are never checked;
* provider event ids are never claimed, so duplicates are processed again;
* only ``in_transit`` and ``delivered`` are recognised, other statuses are
  reported as failures;
* ``occurred_at`` is forwarded verbatim instead of being normalised to UTC;
* every non-success orders response is lumped together, and failures neither
  release a claim nor distinguish retryable from permanent errors;
* malformed input or an orders exception aborts the whole batch;
* ``reconcile`` reads only the first carrier page.
"""

from __future__ import annotations

import json

from . import config

# Legacy partial mapping: out_for_delivery and exception are still missing.
_SUPPORTED_STATUSES = frozenset({"in_transit", "delivered"})


def _empty_result() -> dict[str, object]:
    return {
        "processed": 0,
        "delivered": 0,
        "duplicates": 0,
        "failed": 0,
        "retryable": 0,
        "already_exists": 0,
        "batchItemFailures": [],
        "permanentItemFailures": [],
    }


def handler(event: dict, context=None) -> dict:
    """Process one SQS-style batch of carrier callbacks (legacy)."""

    records = event.get("Records", []) if isinstance(event, dict) else []
    orders = getattr(context, "orders", None) if context is not None else None
    result = _empty_result()

    for index, record in enumerate(records):
        message_id = record.get("messageId") or f"record-{index}"
        # Legacy behaviour: a bad body raises and aborts the entire batch.
        payload = json.loads(record["body"])
        status = str(payload.get("status", "")).strip().lower()
        provider_event_id = payload.get("provider_event_id")

        if status not in _SUPPORTED_STATUSES:
            result["failed"] += 1
            result["batchItemFailures"].append(
                {
                    "itemIdentifier": message_id,
                    "error": "unknown_status",
                    "provider_event_id": provider_event_id,
                }
            )
            continue

        # Legacy behaviour: no signature check, no dedup, no time normalisation,
        # and an exception from orders is not contained per record.
        response = orders.update_shipping(
            payload.get("tracking_no"),
            status,
            payload.get("occurred_at"),
            provider_event_id,
        )
        if isinstance(response, dict) and response.get("ok"):
            result["processed"] += 1
            if status == "delivered":
                result["delivered"] += 1
        else:
            # Legacy behaviour: all errors look retryable and nothing is released.
            result["failed"] += 1
            result["batchItemFailures"].append(
                {
                    "itemIdentifier": message_id,
                    "error": "orders_failed",
                    "provider_event_id": provider_event_id,
                }
            )

    result["retryable"] = len(result["batchItemFailures"])
    return result


def reconcile(event: dict, context=None) -> dict:
    """Summarise carrier tracking events (legacy: first page only)."""

    tracking_no = event.get("tracking_no")
    page_size = event.get("page_size")
    carrier = getattr(context, "carrier", None) if context is not None else None

    # Legacy behaviour: one call only; next_page_token is ignored.
    page = carrier.list_tracks(tracking_no, page_size, page_token=None)
    items = page.get("items", [])
    status_counts: dict[str, int] = {}
    for item in items:
        status = item.get("status")
        status_counts[status] = status_counts.get(status, 0) + 1

    return {
        "pages": 1,
        "count": len(items),
        "status_counts": status_counts,
        "tracking_no": tracking_no,
    }
