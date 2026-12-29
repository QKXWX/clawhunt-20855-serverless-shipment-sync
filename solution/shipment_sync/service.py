"""Core batch handler and reconciler for shipment_sync."""

from __future__ import annotations

import json
from typing import Any

from . import config
from .signing import verify_signature
from .timeutil import normalize_occurred_at

_MISSING = object()


class _ProcessDefaultStore:
    """Process-local demo store used when ``context.store`` is missing/None."""

    def __init__(self) -> None:
        self._claimed: set[str] = set()

    def claim_provider_event(self, provider_event_id: str) -> bool:
        if provider_event_id in self._claimed:
            return False
        self._claimed.add(provider_event_id)
        return True

    def release_provider_event(self, provider_event_id: str) -> None:
        self._claimed.discard(provider_event_id)


_DEFAULT_STORE = _ProcessDefaultStore()


def _attribute(obj: Any, name: str) -> Any:
    if obj is None:
        return _MISSING
    return getattr(obj, name, _MISSING)


def _empty_result() -> dict[str, Any]:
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


def _item_identifier(record: Any, index: int) -> str:
    if isinstance(record, dict):
        message_id = record.get("messageId")
        if isinstance(message_id, str) and message_id:
            return message_id
    return f"record-{index}"


def _provider_id_hint(payload: Any) -> str | None:
    if isinstance(payload, dict):
        provider_event_id = payload.get("provider_event_id")
        if isinstance(provider_event_id, str) and provider_event_id:
            return provider_event_id
    return None


def _failure_entry(
    item_identifier: str, error: str, provider_event_id: str | None = None
) -> dict[str, Any]:
    return {
        "itemIdentifier": item_identifier,
        "error": error,
        "provider_event_id": provider_event_id,
    }


def _records_from_event(event: Any) -> list:
    if not isinstance(event, dict):
        return []
    records = event.get("Records", [])
    if records is None:
        return []
    if not isinstance(records, list):
        raise ValueError("event.Records must be a list")
    return records


def _classify_orders_response(response: Any) -> tuple[str, str | None]:
    """Map an orders response to (outcome, failure_code).

    Outcomes are ``success``, ``already_exists``, ``retryable`` and
    ``permanent``.
    """

    if not isinstance(response, dict):
        return "retryable", config.ORDERS_MALFORMED_RESPONSE
    status = response.get("status")
    if isinstance(status, bool) or not isinstance(status, int):
        return "retryable", config.ORDERS_MALFORMED_RESPONSE
    if status == 409:
        return "already_exists", None
    if status == 429:
        return "retryable", config.ORDERS_RATE_LIMITED
    if 500 <= status <= 599:
        return "retryable", config.ORDERS_SERVER_ERROR
    if 400 <= status <= 499:
        return "permanent", config.ORDERS_REJECTED
    if 200 <= status <= 299:
        if response.get("ok") is not True:
            return "retryable", config.ORDERS_MALFORMED_RESPONSE
        entry_id = response.get("entry_id")
        if not isinstance(entry_id, str) or not entry_id.strip():
            return "retryable", config.ORDERS_MISSING_ENTRY_ID
        return "success", None
    return "retryable", config.ORDERS_MALFORMED_RESPONSE


class ShipmentSyncService:
    """One instance handles one Lambda invocation."""

    def __init__(self, context: Any = None) -> None:
        self._context = context

    # ------------------------------------------------------------------ batch
    def handle_batch(self, event: Any) -> dict[str, Any]:
        records = _records_from_event(event)

        raw_secret = _attribute(self._context, "signing_secret")
        if raw_secret is _MISSING or raw_secret is None:
            secret = config.DEFAULT_SIGNING_SECRET
        elif isinstance(raw_secret, str) and raw_secret:
            secret = raw_secret
        else:
            return self._config_failure(records, config.INVALID_SIGNING_SECRET)

        orders = _attribute(self._context, "orders")
        if orders is _MISSING or orders is None:
            return self._config_failure(records, config.ORDERS_UNAVAILABLE)

        store = _attribute(self._context, "store")
        if store is _MISSING or store is None:
            store = _DEFAULT_STORE

        result = _empty_result()

        for index, record in enumerate(records):
            item_id = _item_identifier(record, index)
            body = record.get("body") if isinstance(record, dict) else None
            if not isinstance(body, str):
                self._add_permanent(result, _failure_entry(item_id, config.INVALID_BODY))
                continue
            try:
                payload = json.loads(body)
            except (json.JSONDecodeError, ValueError):
                self._add_permanent(result, _failure_entry(item_id, config.INVALID_BODY))
                continue
            if not isinstance(payload, dict):
                self._add_permanent(result, _failure_entry(item_id, config.INVALID_BODY))
                continue

            provider_id_hint = _provider_id_hint(payload)

            missing_or_invalid = False
            for field in config.REQUIRED_FIELDS:
                value = payload.get(field)
                if not isinstance(value, str) or not value.strip():
                    missing_or_invalid = True
                    break
            if missing_or_invalid:
                self._add_permanent(
                    result,
                    _failure_entry(item_id, config.INVALID_FIELD, provider_id_hint),
                )
                continue

            if not verify_signature(payload, payload.get("signature"), secret):
                self._add_permanent(
                    result,
                    _failure_entry(item_id, config.INVALID_SIGNATURE, provider_id_hint),
                )
                continue

            status = payload["status"].strip().lower()
            if status not in config.ALLOWED_STATUSES:
                self._add_permanent(
                    result,
                    _failure_entry(item_id, config.UNKNOWN_STATUS, provider_id_hint),
                )
                continue

            try:
                occurred_at = normalize_occurred_at(payload["occurred_at"])
            except ValueError:
                self._add_permanent(
                    result,
                    _failure_entry(item_id, config.INVALID_OCCURRED_AT, provider_id_hint),
                )
                continue

            provider_event_id = payload["provider_event_id"]
            tracking_no = payload["tracking_no"]

            if not store.claim_provider_event(provider_event_id):
                result["duplicates"] += 1
                continue

            try:
                response = orders.update_shipping(
                    tracking_no, status, occurred_at, provider_event_id
                )
            except Exception:
                store.release_provider_event(provider_event_id)
                self._add_retryable(
                    result,
                    _failure_entry(
                        item_id, config.ORDERS_TRANSPORT_ERROR, provider_event_id
                    ),
                )
                continue

            outcome, error_code = _classify_orders_response(response)
            if outcome == "success":
                result["processed"] += 1
                if status == "delivered":
                    result["delivered"] += 1
            elif outcome == "already_exists":
                result["processed"] += 1
                result["already_exists"] += 1
                if status == "delivered":
                    result["delivered"] += 1
            elif outcome == "retryable":
                store.release_provider_event(provider_event_id)
                self._add_retryable(
                    result,
                    _failure_entry(item_id, error_code, provider_event_id),
                )
            else:
                store.release_provider_event(provider_event_id)
                self._add_permanent(
                    result,
                    _failure_entry(item_id, error_code, provider_event_id),
                )

        result["failed"] = result["retryable"] + len(result["permanentItemFailures"])
        return result

    @staticmethod
    def _add_retryable(result: dict[str, Any], entry: dict[str, Any]) -> None:
        result["retryable"] += 1
        result["batchItemFailures"].append(entry)

    @staticmethod
    def _add_permanent(result: dict[str, Any], entry: dict[str, Any]) -> None:
        result["permanentItemFailures"].append(entry)

    @staticmethod
    def _config_failure(records: list, error_code: str) -> dict[str, Any]:
        result = _empty_result()
        for index, record in enumerate(records):
            result["permanentItemFailures"].append(
                _failure_entry(_item_identifier(record, index), error_code)
            )
        result["failed"] = len(result["permanentItemFailures"])
        return result

    # -------------------------------------------------------------- reconcile
    def reconcile(self, event: Any) -> dict[str, Any]:
        if not isinstance(event, dict):
            raise ValueError("event must be an object")

        tracking_no = event.get("tracking_no")
        if not isinstance(tracking_no, str) or not tracking_no.strip():
            raise ValueError("tracking_no must be a non-empty string")

        if "page_size" not in event:
            page_size = config.DEFAULT_PAGE_SIZE
        else:
            page_size = event["page_size"]
        if (
            isinstance(page_size, bool)
            or not isinstance(page_size, int)
            or not (config.MIN_PAGE_SIZE <= page_size <= config.MAX_PAGE_SIZE)
        ):
            raise ValueError("page_size must be an integer between 1 and 100")

        carrier = _attribute(self._context, "carrier")
        if (
            carrier is _MISSING
            or carrier is None
            or not callable(getattr(carrier, "list_tracks", None))
        ):
            raise ValueError("context.carrier.list_tracks is required")

        token: str | None = None
        seen_tokens: set[str] = set()
        pages = 0
        count = 0
        status_counts: dict[str, int] = {}

        while True:
            page = carrier.list_tracks(tracking_no, page_size, page_token=token)
            pages += 1

            if not isinstance(page, dict) or "items" not in page or "next_page_token" not in page:
                raise ValueError("malformed carrier page")
            items = page["items"]
            if not isinstance(items, list):
                raise ValueError("malformed carrier page: items must be a list")
            next_token = page["next_page_token"]
            if next_token is not None and (
                not isinstance(next_token, str) or next_token == ""
            ):
                raise ValueError(
                    "malformed carrier page: next_page_token must be None or a non-empty string"
                )

            for item in items:
                if not isinstance(item, dict):
                    raise ValueError("malformed carrier item")
                raw_status = item.get("status")
                if not isinstance(raw_status, str):
                    raise ValueError("malformed carrier item: status must be a string")
                status = raw_status.strip().lower()
                if not status:
                    raise ValueError("malformed carrier item: status must not be blank")
                status_counts[status] = status_counts.get(status, 0) + 1
                count += 1

            if next_token is None:
                break
            if next_token in seen_tokens:
                raise ValueError("carrier pagination token cycle detected")
            seen_tokens.add(next_token)
            token = next_token

        return {
            "pages": pages,
            "count": count,
            "status_counts": status_counts,
            "tracking_no": tracking_no,
        }
