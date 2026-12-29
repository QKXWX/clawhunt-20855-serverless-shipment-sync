"""Target-independent support code for the shipment_sync verifier.

The target implementation is selected exclusively through the
``SHIPMENT_SYNC_TARGET_ROOT`` environment variable. This module only relies on
the public entry points ``shipment_sync.handler.handler`` and
``shipment_sync.handler.reconcile``; it never imports target-internal modules.

It provides:

* signature/record builders used by the tests;
* ``VerifierStore``, ``FakeOrders`` and ``FakeCarrier`` test doubles;
* ``HandlerOracle``, an independent model of the callback contract used by the
  randomized tests.
"""

from __future__ import annotations

import copy
import hashlib
import hmac
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

_target = os.environ.get("SHIPMENT_SYNC_TARGET_ROOT")
if not _target:
    raise RuntimeError(
        "SHIPMENT_SYNC_TARGET_ROOT is not set; run this suite through verifier/run.py"
    )
TARGET_ROOT = Path(_target).resolve()
_target_str = str(TARGET_ROOT)
while _target_str in sys.path:
    sys.path.remove(_target_str)
sys.path.insert(0, _target_str)

# Published demo/test secret; never a real credential.
DEFAULT_SECRET = "shipment-sync-demo-signing-secret"
SIGNATURE_FIELDS = (
    "event_id",
    "provider_event_id",
    "tracking_no",
    "carrier_code",
    "status",
    "occurred_at",
)
ALLOWED_STATUSES = ("in_transit", "out_for_delivery", "delivered", "exception")
_HEX_DIGITS = frozenset("0123456789abcdefABCDEF")
MISSING = object()


# --------------------------------------------------------------------------
# Result helpers
# --------------------------------------------------------------------------
def empty_result() -> dict[str, Any]:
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


def failure_entry(
    item_identifier: str, error: str, provider_event_id: str | None = None
) -> dict[str, Any]:
    return {
        "itemIdentifier": item_identifier,
        "error": error,
        "provider_event_id": provider_event_id,
    }


# --------------------------------------------------------------------------
# Record builders
# --------------------------------------------------------------------------
def base_fields(**overrides: Any) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "event_id": "evt-0001",
        "provider_event_id": "pe-0001",
        "tracking_no": "SF1000000001",
        "carrier_code": "SF",
        "status": "delivered",
        "occurred_at": "2026-01-15T08:30:00Z",
    }
    fields.update(overrides)
    return fields


def sign_fields(fields: dict[str, Any], secret: str = DEFAULT_SECRET) -> str:
    canonical = "\n".join(fields[name] for name in SIGNATURE_FIELDS)
    return hmac.new(
        secret.encode("utf-8"), canonical.encode("utf-8"), hashlib.sha256
    ).hexdigest()


def record_from_fields(
    message_id: str,
    fields: dict[str, Any],
    *,
    secret: str = DEFAULT_SECRET,
    signature: Any = "auto",
    omit_signature: bool = False,
) -> dict[str, Any]:
    payload = dict(fields)
    if not omit_signature:
        if signature == "auto":
            payload["signature"] = sign_fields(fields, secret)
        else:
            payload["signature"] = signature
    return {
        "messageId": message_id,
        "body": json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
    }


def signed_record(
    message_id: str,
    *,
    secret: str = DEFAULT_SECRET,
    signature: Any = "auto",
    omit_signature: bool = False,
    **overrides: Any,
) -> dict[str, Any]:
    fields = base_fields(**overrides)
    return record_from_fields(
        message_id,
        fields,
        secret=secret,
        signature=signature,
        omit_signature=omit_signature,
    )


def raw_record(message_id: str, body: str) -> dict[str, Any]:
    return {"messageId": message_id, "body": body}


def make_event(*records: dict[str, Any]) -> dict[str, Any]:
    return {"Records": list(records)}


def make_context(
    *,
    store: Any = MISSING,
    orders: Any = MISSING,
    carrier: Any = MISSING,
    signing_secret: Any = MISSING,
) -> SimpleNamespace:
    context = SimpleNamespace()
    if store is not MISSING:
        context.store = store
    if orders is not MISSING:
        context.orders = orders
    if carrier is not MISSING:
        context.carrier = carrier
    if signing_secret is not MISSING:
        context.signing_secret = signing_secret
    return context


def expected_utc(value: str) -> str:
    """Independent reference implementation of the timestamp contract."""

    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("invalid timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("timestamp must be timezone-aware")
    try:
        utc = parsed.astimezone(timezone.utc).replace(microsecond=0)
    except (OverflowError, OSError, ValueError) as exc:
        raise ValueError("timestamp out of range") from exc
    return (
        f"{utc.year:04d}-{utc.month:02d}-{utc.day:02d}"
        f"T{utc.hour:02d}:{utc.minute:02d}:{utc.second:02d}Z"
    )


# --------------------------------------------------------------------------
# Test doubles
# --------------------------------------------------------------------------
class VerifierStore:
    """Independent provider-event claim store with call recording."""

    def __init__(self) -> None:
        self.claimed: set[str] = set()
        self.claim_calls: list[str] = []
        self.release_calls: list[str] = []

    def claim_provider_event(self, provider_event_id: str) -> bool:
        self.claim_calls.append(provider_event_id)
        if provider_event_id in self.claimed:
            return False
        self.claimed.add(provider_event_id)
        return True

    def release_provider_event(self, provider_event_id: str) -> None:
        self.release_calls.append(provider_event_id)
        self.claimed.discard(provider_event_id)


class FakeOrders:
    """Records calls and delegates responses to a configurable behaviour."""

    def __init__(self, behavior: Callable[..., Any] | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self._behavior = behavior

    def update_shipping(
        self,
        tracking_no: str,
        status: str,
        occurred_at: str,
        provider_event_id: str,
    ) -> Any:
        self.calls.append(
            {
                "tracking_no": tracking_no,
                "status": status,
                "occurred_at": occurred_at,
                "provider_event_id": provider_event_id,
            }
        )
        if self._behavior is None:
            return {
                "ok": True,
                "status": 200,
                "entry_id": f"entry-{len(self.calls)}",
            }
        result = self._behavior(tracking_no, status, occurred_at, provider_event_id)
        if isinstance(result, BaseException):
            raise result
        return result


def scripted_orders(items: list[Any]) -> FakeOrders:
    """Return orders responses/exceptions from ``items`` in call order."""

    queue = list(items)

    def behavior(*_args: Any) -> Any:
        if not queue:
            raise AssertionError("orders.update_shipping called more often than scripted")
        item = queue.pop(0)
        if isinstance(item, BaseException):
            raise item
        return copy.deepcopy(item)

    return FakeOrders(behavior)


class FakeCarrier:
    """Token-keyed fake carrier with call recording and failure injection."""

    def __init__(self, pages: Any, *, error: BaseException | None = None) -> None:
        self.pages = pages
        self.error = error
        self.calls: list[dict[str, Any]] = []

    def list_tracks(
        self, tracking_no: str, page_size: int, page_token: str | None = None
    ) -> Any:
        self.calls.append(
            {
                "tracking_no": tracking_no,
                "page_size": page_size,
                "page_token": page_token,
            }
        )
        if self.error is not None:
            raise self.error
        if callable(self.pages):
            page = self.pages(tracking_no, page_size, page_token)
        else:
            if page_token not in self.pages:
                raise AssertionError(f"unexpected carrier page_token: {page_token!r}")
            page = self.pages[page_token]
        if isinstance(page, BaseException):
            raise page
        return copy.deepcopy(page)


OK_RESPONSE: dict[str, Any] = {"ok": True, "status": 200, "entry_id": "entry-ok"}
ALREADY_EXISTS_RESPONSE: dict[str, Any] = {
    "ok": False,
    "status": 409,
    "error": "already_exists",
}
RATE_LIMITED_RESPONSE: dict[str, Any] = {
    "ok": False,
    "status": 429,
    "error": "rate_limited",
}
SERVER_ERROR_RESPONSE: dict[str, Any] = {
    "ok": False,
    "status": 500,
    "error": "internal_error",
}
REJECTED_RESPONSE: dict[str, Any] = {
    "ok": False,
    "status": 400,
    "error": "bad_request",
}
REJECTED_422_RESPONSE: dict[str, Any] = {
    "ok": False,
    "status": 422,
    "error": "validation_error",
}

PLAN_RESPONSES: dict[str, Any] = {
    "ok": {"ok": True, "status": 200, "entry_id": "entry-ok"},
    "already_exists": {"ok": False, "status": 409, "error": "already_exists"},
    "rate_limited": {"ok": False, "status": 429, "error": "rate_limited"},
    "server_error": {"ok": False, "status": 503, "error": "unavailable"},
    "rejected": {"ok": False, "status": 422, "error": "validation_error"},
    "missing_entry_id": {"ok": True, "status": 200},
    "malformed": {"ok": False, "status": 200, "entry_id": "entry-x"},
}
PLAN_NAMES = (
    "ok",
    "already_exists",
    "rate_limited",
    "server_error",
    "rejected",
    "transport_error",
    "missing_entry_id",
    "malformed",
)


def plan_orders(plans: dict[str, str]) -> FakeOrders:
    """FakeOrders whose response is determined by ``plans[provider_event_id]``."""

    def behavior(
        tracking_no: str,
        status: str,
        occurred_at: str,
        provider_event_id: str,
    ) -> Any:
        plan = plans[provider_event_id]
        if plan == "transport_error":
            raise ConnectionError(
                f"simulated orders transport failure for {provider_event_id}"
            )
        return copy.deepcopy(PLAN_RESPONSES[plan])

    return FakeOrders(behavior)


# --------------------------------------------------------------------------
# Independent oracle for randomized callback batches
# --------------------------------------------------------------------------
class HandlerOracle:
    """Model of the callback-batch contract, independent of any target code."""

    def __init__(self, secret: str = DEFAULT_SECRET, plans: dict[str, str] | None = None):
        self.secret = secret
        self.plans = dict(plans or {})
        self.claimed: set[str] = set()
        self.orders_calls: list[dict[str, Any]] = []

    @staticmethod
    def _permanent(out: dict[str, Any], entry: dict[str, Any]) -> None:
        out["permanentItemFailures"].append(entry)

    @staticmethod
    def _retryable(out: dict[str, Any], entry: dict[str, Any]) -> None:
        out["retryable"] += 1
        out["batchItemFailures"].append(entry)

    def run(self, event: dict[str, Any]) -> dict[str, Any]:
        out = empty_result()
        records = event.get("Records", []) if isinstance(event, dict) else []
        for index, record in enumerate(records):
            message_id = record.get("messageId") if isinstance(record, dict) else None
            item_id = (
                message_id
                if isinstance(message_id, str) and message_id
                else f"record-{index}"
            )
            body = record.get("body") if isinstance(record, dict) else None
            if not isinstance(body, str):
                self._permanent(out, failure_entry(item_id, "invalid_body"))
                continue
            try:
                payload = json.loads(body)
            except (ValueError, TypeError):
                self._permanent(out, failure_entry(item_id, "invalid_body"))
                continue
            if not isinstance(payload, dict):
                self._permanent(out, failure_entry(item_id, "invalid_body"))
                continue

            pid_hint = payload.get("provider_event_id")
            if not isinstance(pid_hint, str) or not pid_hint:
                pid_hint = None

            invalid_field = False
            for field in SIGNATURE_FIELDS:
                value = payload.get(field)
                if not isinstance(value, str) or not value.strip():
                    invalid_field = True
                    break
            if invalid_field:
                self._permanent(out, failure_entry(item_id, "invalid_field", pid_hint))
                continue

            signature = payload.get("signature")
            expected = sign_fields(payload, self.secret)
            signature_ok = (
                isinstance(signature, str)
                and len(signature) == 64
                and all(char in _HEX_DIGITS for char in signature)
                and hmac.compare_digest(expected, signature.lower())
            )
            if not signature_ok:
                self._permanent(
                    out, failure_entry(item_id, "invalid_signature", pid_hint)
                )
                continue

            status = payload["status"].strip().lower()
            if status not in ALLOWED_STATUSES:
                self._permanent(out, failure_entry(item_id, "unknown_status", pid_hint))
                continue

            try:
                occurred_at = expected_utc(payload["occurred_at"])
            except ValueError:
                self._permanent(
                    out, failure_entry(item_id, "invalid_occurred_at", pid_hint)
                )
                continue

            provider_event_id = payload["provider_event_id"]
            if provider_event_id in self.claimed:
                out["duplicates"] += 1
                continue
            self.claimed.add(provider_event_id)
            self.orders_calls.append(
                {
                    "tracking_no": payload["tracking_no"],
                    "status": status,
                    "occurred_at": occurred_at,
                    "provider_event_id": provider_event_id,
                }
            )
            plan = self.plans[provider_event_id]

            if plan in ("ok", "already_exists"):
                out["processed"] += 1
                if plan == "already_exists":
                    out["already_exists"] += 1
                if status == "delivered":
                    out["delivered"] += 1
                continue

            self.claimed.discard(provider_event_id)
            if plan == "rate_limited":
                self._retryable(
                    out,
                    failure_entry(item_id, "orders_rate_limited", provider_event_id),
                )
            elif plan == "server_error":
                self._retryable(
                    out,
                    failure_entry(item_id, "orders_server_error", provider_event_id),
                )
            elif plan == "transport_error":
                self._retryable(
                    out,
                    failure_entry(item_id, "orders_transport_error", provider_event_id),
                )
            elif plan == "missing_entry_id":
                self._retryable(
                    out,
                    failure_entry(item_id, "orders_missing_entry_id", provider_event_id),
                )
            elif plan == "malformed":
                self._retryable(
                    out,
                    failure_entry(item_id, "orders_malformed_response", provider_event_id),
                )
            elif plan == "rejected":
                self._permanent(
                    out,
                    failure_entry(item_id, "orders_rejected", provider_event_id),
                )
            else:  # pragma: no cover - guarded by the test generator
                raise AssertionError(f"unknown oracle plan: {plan!r}")

        out["failed"] = out["retryable"] + len(out["permanentItemFailures"])
        return out


# --------------------------------------------------------------------------
# Randomized data helpers
# --------------------------------------------------------------------------
def random_time(rng: Any) -> str:
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    instant = base + timedelta(
        days=rng.randrange(0, 365),
        hours=rng.randrange(0, 24),
        minutes=rng.randrange(0, 60),
        seconds=rng.randrange(0, 60),
        microseconds=rng.randrange(0, 1_000_000),
    )
    offset_hours = rng.choice([-8, -5, 0, 5, 8])
    local = instant.astimezone(timezone(timedelta(hours=offset_hours)))
    return local.isoformat(timespec="microseconds")


def random_raw_status(rng: Any, status: str) -> str:
    variant = rng.randrange(4)
    if variant == 0:
        return status
    if variant == 1:
        return status.upper()
    if variant == 2:
        return status.capitalize()
    return "  " + status + "  "
