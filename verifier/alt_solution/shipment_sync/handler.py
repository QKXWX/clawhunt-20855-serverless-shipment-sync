"""Alternative single-file implementation of the shipment_sync contract.

This implementation deliberately has a different shape from ``solution/``:
everything lives in one module and is organised around the ``ShipmentSyncApp``
service class. It only uses the public entry points exercised by the verifier.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from datetime import datetime, timezone

__all__ = ["handler", "reconcile", "ShipmentSyncApp"]

# Published demo/test secret; never use in production.
DEFAULT_SECRET = "shipment-sync-demo-signing-secret"
STATUSES = frozenset(
    {"in_transit", "out_for_delivery", "delivered", "exception"}
)
FIELDS = (
    "event_id",
    "provider_event_id",
    "tracking_no",
    "carrier_code",
    "status",
    "occurred_at",
)
_HEX64 = re.compile(r"^[0-9a-fA-F]{64}$")
_DEFAULT_PAGE_SIZE = 50


class _FallbackStore:
    """Process-local claim table used when no store is supplied (demo only)."""

    def __init__(self) -> None:
        self._ids: set[str] = set()

    def claim_provider_event(self, provider_event_id: str) -> bool:
        if provider_event_id in self._ids:
            return False
        self._ids.add(provider_event_id)
        return True

    def release_provider_event(self, provider_event_id: str) -> None:
        self._ids.discard(provider_event_id)


_FALLBACK_STORE = _FallbackStore()


def _blank_result() -> dict:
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


class ShipmentSyncApp:
    """One application object per invocation."""

    def __init__(self, context=None) -> None:
        self.context = context

    # ------------------------------------------------------------------
    def _attr(self, name: str):
        if self.context is None:
            return None
        return getattr(self.context, name, None)

    @staticmethod
    def _records(event) -> list:
        if not isinstance(event, dict):
            return []
        records = event.get("Records", [])
        if records is None:
            return []
        if not isinstance(records, list):
            raise ValueError("event.Records must be a list")
        return records

    @staticmethod
    def _item_id(record, index: int) -> str:
        if isinstance(record, dict):
            message_id = record.get("messageId")
            if isinstance(message_id, str) and message_id:
                return message_id
        return f"record-{index}"

    @staticmethod
    def _entry(item_id: str, error: str, pid=None) -> dict:
        return {
            "itemIdentifier": item_id,
            "error": error,
            "provider_event_id": pid,
        }

    @classmethod
    def _permanent(cls, result: dict, item_id: str, error: str, pid=None) -> None:
        result["permanentItemFailures"].append(cls._entry(item_id, error, pid))

    @classmethod
    def _retryable(cls, result: dict, item_id: str, error: str, pid=None) -> None:
        result["retryable"] += 1
        result["batchItemFailures"].append(cls._entry(item_id, error, pid))

    @classmethod
    def _all_failed(cls, records: list, error: str) -> dict:
        result = _blank_result()
        for index, record in enumerate(records):
            cls._permanent(result, cls._item_id(record, index), error)
        result["failed"] = len(result["permanentItemFailures"])
        return result

    @staticmethod
    def _parse_body(record) -> dict | None:
        if not isinstance(record, dict):
            return None
        body = record.get("body")
        if not isinstance(body, str):
            return None
        try:
            payload = json.loads(body)
        except (TypeError, ValueError):
            return None
        return payload if isinstance(payload, dict) else None

    @staticmethod
    def _fields_ok(payload: dict) -> bool:
        for name in FIELDS:
            value = payload.get(name)
            if not isinstance(value, str) or not value.strip():
                return False
        return True

    @staticmethod
    def _pid_hint(payload: dict):
        value = payload.get("provider_event_id")
        return value if isinstance(value, str) and value else None

    @staticmethod
    def _signature_ok(payload: dict, secret: str) -> bool:
        signature = payload.get("signature")
        if not isinstance(signature, str) or _HEX64.match(signature) is None:
            return False
        canonical = "\n".join(payload[name] for name in FIELDS)
        expected = hmac.new(
            secret.encode("utf-8"),
            canonical.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        return hmac.compare_digest(expected, signature.lower())

    @staticmethod
    def _normalize_time(raw: str) -> str | None:
        try:
            stamp = datetime.fromisoformat(raw)
            if stamp.tzinfo is None or stamp.utcoffset() is None:
                return None
            utc = stamp.astimezone(timezone.utc).replace(microsecond=0)
        except (TypeError, ValueError, OverflowError, OSError):
            return None
        return (
            f"{utc.year:04d}-{utc.month:02d}-{utc.day:02d}"
            f"T{utc.hour:02d}:{utc.minute:02d}:{utc.second:02d}Z"
        )

    @staticmethod
    def _classify(response):
        if not isinstance(response, dict):
            return "retry", "orders_malformed_response"
        status = response.get("status")
        if type(status) is not int:
            return "retry", "orders_malformed_response"
        if status == 409:
            return "already", None
        if status == 429:
            return "retry", "orders_rate_limited"
        if 500 <= status < 600:
            return "retry", "orders_server_error"
        if 400 <= status < 500:
            return "permanent", "orders_rejected"
        if 200 <= status < 300:
            if response.get("ok") is not True:
                return "retry", "orders_malformed_response"
            entry_id = response.get("entry_id")
            if not isinstance(entry_id, str) or not entry_id.strip():
                return "retry", "orders_missing_entry_id"
            return "ok", None
        return "retry", "orders_malformed_response"

    @staticmethod
    def _record_success(result: dict, status: str, *, already: bool) -> None:
        result["processed"] += 1
        if already:
            result["already_exists"] += 1
        if status == "delivered":
            result["delivered"] += 1

    # ------------------------------------------------------------------
    def handle(self, event) -> dict:
        records = self._records(event)

        secret = self._attr("signing_secret")
        if secret is None:
            secret = DEFAULT_SECRET
        elif not isinstance(secret, str) or secret == "":
            return self._all_failed(records, "invalid_signing_secret")

        orders = self._attr("orders")
        if orders is None:
            return self._all_failed(records, "orders_unavailable")

        store = self._attr("store")
        if store is None:
            store = _FALLBACK_STORE

        result = _blank_result()
        for index, record in enumerate(records):
            item_id = self._item_id(record, index)

            payload = self._parse_body(record)
            if payload is None:
                self._permanent(result, item_id, "invalid_body")
                continue
            pid_hint = self._pid_hint(payload)

            if not self._fields_ok(payload):
                self._permanent(result, item_id, "invalid_field", pid_hint)
                continue

            if not self._signature_ok(payload, secret):
                self._permanent(result, item_id, "invalid_signature", pid_hint)
                continue

            status = payload["status"].strip().lower()
            if status not in STATUSES:
                self._permanent(result, item_id, "unknown_status", pid_hint)
                continue

            occurred_at = self._normalize_time(payload["occurred_at"])
            if occurred_at is None:
                self._permanent(result, item_id, "invalid_occurred_at", pid_hint)
                continue

            provider_event_id = payload["provider_event_id"]
            if not store.claim_provider_event(provider_event_id):
                result["duplicates"] += 1
                continue

            try:
                response = orders.update_shipping(
                    payload["tracking_no"],
                    status,
                    occurred_at,
                    provider_event_id,
                )
            except Exception:
                store.release_provider_event(provider_event_id)
                self._retryable(
                    result,
                    item_id,
                    "orders_transport_error",
                    provider_event_id,
                )
                continue

            outcome, code = self._classify(response)
            if outcome == "ok":
                self._record_success(result, status, already=False)
            elif outcome == "already":
                self._record_success(result, status, already=True)
            elif outcome == "retry":
                store.release_provider_event(provider_event_id)
                self._retryable(result, item_id, code, provider_event_id)
            else:
                store.release_provider_event(provider_event_id)
                self._permanent(result, item_id, code, provider_event_id)

        result["failed"] = result["retryable"] + len(
            result["permanentItemFailures"]
        )
        return result

    # ------------------------------------------------------------------
    def reconcile(self, event) -> dict:
        if not isinstance(event, dict):
            raise ValueError("event must be an object")

        tracking_no = event.get("tracking_no")
        if not isinstance(tracking_no, str) or not tracking_no.strip():
            raise ValueError("tracking_no must be a non-empty string")

        if "page_size" in event:
            page_size = event["page_size"]
        else:
            page_size = _DEFAULT_PAGE_SIZE
        if type(page_size) is not int or not (1 <= page_size <= 100):
            raise ValueError("page_size must be an integer between 1 and 100")

        carrier = self._attr("carrier")
        list_tracks = (
            getattr(carrier, "list_tracks", None) if carrier is not None else None
        )
        if not callable(list_tracks):
            raise ValueError("context.carrier.list_tracks is required")

        token = None
        seen_tokens: set[str] = set()
        pages = 0
        count = 0
        status_counts: dict[str, int] = {}

        while True:
            page = carrier.list_tracks(
                tracking_no, page_size, page_token=token
            )
            pages += 1

            if not isinstance(page, dict):
                raise ValueError("malformed carrier page")
            if "items" not in page or "next_page_token" not in page:
                raise ValueError("malformed carrier page")
            items = page["items"]
            if not isinstance(items, list):
                raise ValueError("malformed carrier page: items must be a list")
            next_token = page["next_page_token"]
            if next_token is not None and (
                not isinstance(next_token, str) or not next_token
            ):
                raise ValueError("malformed carrier page: bad next_page_token")

            for item in items:
                if not isinstance(item, dict):
                    raise ValueError("malformed carrier item")
                raw_status = item.get("status")
                if not isinstance(raw_status, str):
                    raise ValueError("malformed carrier item: bad status")
                normalized = raw_status.strip().lower()
                if not normalized:
                    raise ValueError("malformed carrier item: empty status")
                status_counts[normalized] = status_counts.get(normalized, 0) + 1
                count += 1

            if next_token is None:
                break
            if next_token in seen_tokens:
                raise ValueError("carrier pagination token cycle")
            seen_tokens.add(next_token)
            token = next_token

        return {
            "pages": pages,
            "count": count,
            "status_counts": status_counts,
            "tracking_no": tracking_no,
        }


def handler(event, context=None) -> dict:
    """Process one SQS-style batch of carrier callbacks."""

    return ShipmentSyncApp(context).handle(event)


def reconcile(event, context=None) -> dict:
    """Read every carrier tracking page and summarise the statuses."""

    return ShipmentSyncApp(context).reconcile(event)
