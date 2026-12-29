"""Basic smoke tests for the shipment_sync workspace.

These tests cover behaviour that already works in the legacy implementation and
must keep working after the integration work is finished. They are deliberately
small: the full acceptance suite lives in ``verifier/``.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import unittest
from types import SimpleNamespace

from shipment_sync.handler import handler, reconcile

DEMO_SECRET = "shipment-sync-demo-signing-secret"
_SIGNATURE_FIELDS = (
    "event_id",
    "provider_event_id",
    "tracking_no",
    "carrier_code",
    "status",
    "occurred_at",
)
_OMIT = object()


def _sign(fields: dict, secret: str = DEMO_SECRET) -> str:
    canonical = "\n".join(fields[name] for name in _SIGNATURE_FIELDS)
    return hmac.new(
        secret.encode("utf-8"), canonical.encode("utf-8"), hashlib.sha256
    ).hexdigest()


def _fields(**overrides) -> dict:
    fields = {
        "event_id": "evt-basic-1",
        "provider_event_id": "pe-basic-1",
        "tracking_no": "SF1000000001",
        "carrier_code": "SF",
        "status": "delivered",
        "occurred_at": "2026-01-15T08:30:00Z",
    }
    fields.update(overrides)
    return fields


def _record(message_id: str, **overrides) -> dict:
    fields = _fields(**overrides)
    payload = dict(fields)
    payload["signature"] = _sign(fields)
    return {"messageId": message_id, "body": json.dumps(payload, ensure_ascii=False)}


class _Store:
    def __init__(self) -> None:
        self.claimed: set[str] = set()

    def claim_provider_event(self, provider_event_id: str) -> bool:
        if provider_event_id in self.claimed:
            return False
        self.claimed.add(provider_event_id)
        return True

    def release_provider_event(self, provider_event_id: str) -> None:
        self.claimed.discard(provider_event_id)


class _Orders:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def update_shipping(
        self,
        tracking_no: str,
        status: str,
        occurred_at: str,
        provider_event_id: str,
    ) -> dict:
        self.calls.append((tracking_no, status, occurred_at, provider_event_id))
        return {"ok": True, "status": 200, "entry_id": f"entry-{len(self.calls)}"}


class _Carrier:
    def __init__(self, pages: dict) -> None:
        self.pages = pages
        self.calls: list[tuple] = []

    def list_tracks(self, tracking_no: str, page_size: int, page_token=None) -> dict:
        self.calls.append((tracking_no, page_size, page_token))
        return self.pages[page_token]


def _context(*, store=None, orders=None, carrier=None, signing_secret=_OMIT):
    attrs = {}
    if store is not None:
        attrs["store"] = store
    if orders is not None:
        attrs["orders"] = orders
    if carrier is not None:
        attrs["carrier"] = carrier
    if signing_secret is not _OMIT:
        attrs["signing_secret"] = signing_secret
    return SimpleNamespace(**attrs)


def _empty_result() -> dict:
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


class ShipmentSyncBasicTests(unittest.TestCase):
    def test_empty_batch_returns_zero_counters(self) -> None:
        store = _Store()
        orders = _Orders()
        context = _context(store=store, orders=orders)
        result = handler({"Records": []}, context)
        self.assertEqual(result, _empty_result())
        self.assertEqual(orders.calls, [])
        self.assertEqual(store.claimed, set())

    def test_delivered_callback_updates_orders(self) -> None:
        store = _Store()
        orders = _Orders()
        event = {
            "Records": [
                _record(
                    "msg-delivered",
                    provider_event_id="pe-delivered",
                    tracking_no="SF1000000001",
                    status="delivered",
                    occurred_at="2026-01-15T08:30:00Z",
                )
            ]
        }
        result = handler(event, _context(store=store, orders=orders))
        self.assertEqual(result["processed"], 1)
        self.assertEqual(result["delivered"], 1)
        self.assertEqual(result["failed"], 0)
        self.assertEqual(result["duplicates"], 0)
        self.assertEqual(result["already_exists"], 0)
        self.assertEqual(result["batchItemFailures"], [])
        self.assertEqual(result["permanentItemFailures"], [])
        self.assertEqual(
            orders.calls,
            [("SF1000000001", "delivered", "2026-01-15T08:30:00Z", "pe-delivered")],
        )

    def test_callback_response_structure(self) -> None:
        context = _context(store=_Store(), orders=_Orders())
        event = {
            "Records": [
                _record(
                    "msg-structure",
                    provider_event_id="pe-structure",
                    status="in_transit",
                    occurred_at="2026-01-16T01:02:03Z",
                )
            ]
        }
        result = handler(event, context)
        self.assertEqual(
            set(result),
            {
                "processed",
                "delivered",
                "duplicates",
                "failed",
                "retryable",
                "already_exists",
                "batchItemFailures",
                "permanentItemFailures",
            },
        )
        for key in (
            "processed",
            "delivered",
            "duplicates",
            "failed",
            "retryable",
            "already_exists",
        ):
            self.assertIsInstance(result[key], int, key)
        self.assertIsInstance(result["batchItemFailures"], list)
        self.assertIsInstance(result["permanentItemFailures"], list)
        self.assertEqual(result["processed"], 1)
        self.assertEqual(result["delivered"], 0)
        self.assertEqual(result["failed"], 0)

    def test_multiple_callbacks_preserve_order(self) -> None:
        orders = _Orders()
        event = {
            "Records": [
                _record(
                    "msg-a",
                    provider_event_id="pe-a",
                    tracking_no="SF1000000001",
                    status="delivered",
                    occurred_at="2026-01-15T08:30:00Z",
                ),
                _record(
                    "msg-b",
                    provider_event_id="pe-b",
                    tracking_no="SF1000000002",
                    status="in_transit",
                    occurred_at="2026-01-15T09:00:00Z",
                ),
            ]
        }
        result = handler(event, _context(orders=orders))
        self.assertEqual(result["processed"], 2)
        self.assertEqual(result["delivered"], 1)
        self.assertEqual(result["failed"], 0)
        self.assertEqual(
            orders.calls,
            [
                ("SF1000000001", "delivered", "2026-01-15T08:30:00Z", "pe-a"),
                ("SF1000000002", "in_transit", "2026-01-15T09:00:00Z", "pe-b"),
            ],
        )

    def test_default_signing_secret_when_context_omits_it(self) -> None:
        orders = _Orders()
        context = SimpleNamespace(store=_Store(), orders=orders)
        event = {
            "Records": [
                _record(
                    "msg-default-secret",
                    provider_event_id="pe-default-secret",
                    status="delivered",
                    occurred_at="2026-01-17T12:00:00Z",
                )
            ]
        }
        result = handler(event, context)
        self.assertEqual(result["processed"], 1)
        self.assertEqual(result["failed"], 0)
        self.assertEqual(len(orders.calls), 1)

    def test_reconcile_single_page_summary(self) -> None:
        carrier = _Carrier(
            {
                None: {
                    "items": [
                        {"status": "in_transit", "occurred_at": "2026-01-15T08:00:00Z"},
                        {"status": "delivered", "occurred_at": "2026-01-16T10:00:00Z"},
                    ],
                    "next_page_token": None,
                }
            }
        )
        result = reconcile(
            {"tracking_no": "SF1000000001", "page_size": 2},
            SimpleNamespace(carrier=carrier),
        )
        self.assertEqual(
            result,
            {
                "pages": 1,
                "count": 2,
                "status_counts": {"in_transit": 1, "delivered": 1},
                "tracking_no": "SF1000000001",
            },
        )
        self.assertEqual(carrier.calls, [("SF1000000001", 2, None)])

    def test_empty_batch_without_context(self) -> None:
        self.assertEqual(handler({"Records": []}, None), _empty_result())


if __name__ == "__main__":
    unittest.main()
