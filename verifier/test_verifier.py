"""Independent acceptance tests for the shipment_sync contract.

Run through ``verifier/run.py --target <dir>``. The target is selected with the
``SHIPMENT_SYNC_TARGET_ROOT`` environment variable and only its public
``shipment_sync.handler`` entry points are imported.
"""

from __future__ import annotations

import random
import unittest

import support
from support import (
    ALLOWED_STATUSES,
    ALREADY_EXISTS_RESPONSE,
    DEFAULT_SECRET,
    PLAN_NAMES,
    RATE_LIMITED_RESPONSE,
    REJECTED_422_RESPONSE,
    REJECTED_RESPONSE,
    SERVER_ERROR_RESPONSE,
    OK_RESPONSE,
    FakeCarrier,
    FakeOrders,
    HandlerOracle,
    VerifierStore,
    base_fields,
    empty_result,
    failure_entry,
    make_context,
    make_event,
    plan_orders,
    random_raw_status,
    random_time,
    raw_record,
    record_from_fields,
    scripted_orders,
    sign_fields,
    signed_record,
)

# Imported only after support has put SHIPMENT_SYNC_TARGET_ROOT first on sys.path.
from shipment_sync.handler import handler, reconcile


class ShipmentSyncVerifierTests(unittest.TestCase):
    maxDiff = None

    # ------------------------------------------------------------------
    # Batch basics
    # ------------------------------------------------------------------
    def test_empty_batch(self) -> None:
        store = VerifierStore()
        orders = FakeOrders()
        result = handler(
            make_event(),
            make_context(store=store, orders=orders, signing_secret=DEFAULT_SECRET),
        )
        self.assertEqual(result, empty_result())
        self.assertEqual(orders.calls, [])
        self.assertEqual(store.claim_calls, [])
        self.assertEqual(store.release_calls, [])
        self.assertEqual(store.claimed, set())

    def test_valid_callbacks_all_statuses_and_field_mapping(self) -> None:
        secret = "unit-test-secret-20855"
        fields_1 = base_fields(
            event_id="evt-1",
            provider_event_id="pe-1",
            tracking_no="SF1001",
            carrier_code="SF",
            status=" Delivered ",
            occurred_at="2026-01-15T10:30:00.987654+08:00",
        )
        fields_2 = base_fields(
            event_id="evt-2",
            provider_event_id="pe-2",
            tracking_no="SF1002",
            carrier_code="YTO",
            status="OUT_FOR_DELIVERY",
            occurred_at="2026-01-15T23:59:59.999999-05:00",
        )
        fields_3 = base_fields(
            event_id="evt-3",
            provider_event_id="pe-3",
            tracking_no="SF1003",
            carrier_code="ZTO",
            status="exception",
            occurred_at="2026-01-16T00:00:00+05:30",
        )
        fields_4 = base_fields(
            event_id="evt-4",
            provider_event_id="pe-4",
            tracking_no="SF1004",
            carrier_code="JD",
            status="in_transit",
            occurred_at="2026-01-16T08:00:00Z",
        )
        records = [
            record_from_fields("msg-1", fields_1, secret=secret),
            record_from_fields("msg-2", fields_2, secret=secret),
            record_from_fields(
                "msg-3",
                fields_3,
                secret=secret,
                signature=sign_fields(fields_3, secret).upper(),
            ),
            record_from_fields("msg-4", fields_4, secret=secret),
        ]
        store = VerifierStore()
        orders = FakeOrders()
        result = handler(
            make_event(*records),
            make_context(store=store, orders=orders, signing_secret=secret),
        )
        expected = empty_result()
        expected.update(processed=4, delivered=1)
        self.assertEqual(result, expected)
        self.assertEqual(
            orders.calls,
            [
                {
                    "tracking_no": "SF1001",
                    "status": "delivered",
                    "occurred_at": "2026-01-15T02:30:00Z",
                    "provider_event_id": "pe-1",
                },
                {
                    "tracking_no": "SF1002",
                    "status": "out_for_delivery",
                    "occurred_at": "2026-01-16T04:59:59Z",
                    "provider_event_id": "pe-2",
                },
                {
                    "tracking_no": "SF1003",
                    "status": "exception",
                    "occurred_at": "2026-01-15T18:30:00Z",
                    "provider_event_id": "pe-3",
                },
                {
                    "tracking_no": "SF1004",
                    "status": "in_transit",
                    "occurred_at": "2026-01-16T08:00:00Z",
                    "provider_event_id": "pe-4",
                },
            ],
        )
        self.assertEqual(store.claimed, {"pe-1", "pe-2", "pe-3", "pe-4"})
        self.assertEqual(store.claim_calls, ["pe-1", "pe-2", "pe-3", "pe-4"])
        self.assertEqual(store.release_calls, [])

    def test_already_exists_409_counts_success(self) -> None:
        orders = scripted_orders([ALREADY_EXISTS_RESPONSE, OK_RESPONSE])
        store = VerifierStore()
        records = [
            signed_record(
                "msg-409",
                provider_event_id="pe-409",
                tracking_no="SF409",
                status="delivered",
                occurred_at="2026-01-10T00:00:00Z",
            ),
            signed_record(
                "msg-200",
                provider_event_id="pe-200",
                tracking_no="SF200",
                status="out_for_delivery",
                occurred_at="2026-01-11T00:00:00Z",
            ),
        ]
        result = handler(
            make_event(*records),
            make_context(store=store, orders=orders, signing_secret=DEFAULT_SECRET),
        )
        expected = empty_result()
        expected.update(processed=2, delivered=1, already_exists=1)
        self.assertEqual(result, expected)
        self.assertEqual(len(orders.calls), 2)
        self.assertEqual(store.claimed, {"pe-409", "pe-200"})
        self.assertEqual(store.release_calls, [])

    # ------------------------------------------------------------------
    # Signatures
    # ------------------------------------------------------------------
    def test_signature_rejections(self) -> None:
        fields_missing = base_fields(
            provider_event_id="pe-sig-1", tracking_no="SF-SIG-1"
        )
        r_missing = record_from_fields(
            "msg-sig-missing", fields_missing, omit_signature=True
        )
        r_wrong = signed_record(
            "msg-sig-wrong",
            provider_event_id="pe-sig-2",
            tracking_no="SF-SIG-2",
            signature="0" * 64,
        )
        r_nonstring = signed_record(
            "msg-sig-nonstring",
            provider_event_id="pe-sig-3",
            tracking_no="SF-SIG-3",
            signature=12345,
        )
        fields_tampered = base_fields(
            provider_event_id="pe-sig-4",
            tracking_no="SF-SIG-4",
            status="delivered",
            occurred_at="2026-01-12T00:00:00Z",
        )
        stale_signature = sign_fields(fields_tampered)
        tampered = dict(fields_tampered, status="exception")
        r_tampered = record_from_fields(
            "msg-sig-tampered", tampered, signature=stale_signature
        )
        r_short = signed_record(
            "msg-sig-short",
            provider_event_id="pe-sig-5",
            tracking_no="SF-SIG-5",
            signature="abc123",
        )
        r_nonhex = signed_record(
            "msg-sig-nonhex",
            provider_event_id="pe-sig-6",
            tracking_no="SF-SIG-6",
            signature="g" * 64,
        )
        records = [
            r_missing,
            r_wrong,
            r_nonstring,
            r_tampered,
            r_short,
            r_nonhex,
        ]
        store = VerifierStore()
        orders = FakeOrders()
        result = handler(
            make_event(*records),
            make_context(store=store, orders=orders, signing_secret=DEFAULT_SECRET),
        )
        expected = empty_result()
        expected["failed"] = 6
        expected["permanentItemFailures"] = [
            failure_entry("msg-sig-missing", "invalid_signature", "pe-sig-1"),
            failure_entry("msg-sig-wrong", "invalid_signature", "pe-sig-2"),
            failure_entry("msg-sig-nonstring", "invalid_signature", "pe-sig-3"),
            failure_entry("msg-sig-tampered", "invalid_signature", "pe-sig-4"),
            failure_entry("msg-sig-short", "invalid_signature", "pe-sig-5"),
            failure_entry("msg-sig-nonhex", "invalid_signature", "pe-sig-6"),
        ]
        self.assertEqual(result, expected)
        self.assertEqual(orders.calls, [])
        self.assertEqual(store.claim_calls, [])
        self.assertEqual(store.claimed, set())

    def test_signature_precedence_over_status_and_time(self) -> None:
        r_bad_sig = signed_record(
            "msg-prec-1",
            provider_event_id="pe-prec-1",
            tracking_no="SF-PREC-1",
            status="returned",
            occurred_at="2026-03-01T10:00:00",
            signature="0" * 64,
        )
        fields_2 = base_fields(
            provider_event_id="pe-prec-2", tracking_no="SF-PREC-2"
        )
        payload_2 = dict(fields_2)
        payload_2["signature"] = "0" * 64
        payload_2.pop("carrier_code")
        r_missing_field = record_from_fields(
            "msg-prec-2", payload_2, signature="0" * 64
        )
        r_status_before_time = signed_record(
            "msg-prec-3",
            provider_event_id="pe-prec-3",
            tracking_no="SF-PREC-3",
            status="returned",
            occurred_at="2026-03-01T10:00:00",
        )
        store = VerifierStore()
        orders = FakeOrders()
        result = handler(
            make_event(r_bad_sig, r_missing_field, r_status_before_time),
            make_context(store=store, orders=orders, signing_secret=DEFAULT_SECRET),
        )
        expected = empty_result()
        expected["failed"] = 3
        expected["permanentItemFailures"] = [
            failure_entry("msg-prec-1", "invalid_signature", "pe-prec-1"),
            failure_entry("msg-prec-2", "invalid_field", "pe-prec-2"),
            failure_entry("msg-prec-3", "unknown_status", "pe-prec-3"),
        ]
        self.assertEqual(result, expected)
        self.assertEqual(orders.calls, [])
        self.assertEqual(store.claim_calls, [])

    # ------------------------------------------------------------------
    # Malformed records / validation
    # ------------------------------------------------------------------
    def test_malformed_json_and_invalid_fields_partial_failure(self) -> None:
        good = signed_record(
            "msg-good",
            provider_event_id="pe-good",
            tracking_no="SF-GOOD",
            status="delivered",
            occurred_at="2026-02-01T00:00:00Z",
        )
        bad_json = raw_record("msg-bad-json", '{"event_id": "evt-broken"')
        not_object = raw_record("msg-not-object", "[1, 2, 3]")

        fields_missing = base_fields(
            provider_event_id="pe-missing-field", tracking_no="SF-MISSING"
        )
        stale_signature = sign_fields(fields_missing)
        payload_missing = dict(fields_missing)
        payload_missing["signature"] = stale_signature
        payload_missing.pop("tracking_no")
        missing_field = record_from_fields(
            "msg-missing-field", payload_missing, signature=stale_signature
        )

        blank_carrier = signed_record(
            "msg-blank-carrier",
            provider_event_id="pe-blank-carrier",
            tracking_no="SF-BLANK",
            carrier_code="   ",
        )
        fields_bad_type = base_fields(
            provider_event_id="pe-bad-event-id",
            tracking_no="SF-BAD-TYPE",
            event_id=123,
        )
        bad_type = record_from_fields(
            "msg-bad-event-id", fields_bad_type, signature="a" * 64
        )

        store = VerifierStore()
        orders = FakeOrders()
        records = [
            good,
            bad_json,
            not_object,
            missing_field,
            blank_carrier,
            bad_type,
        ]
        result = handler(
            make_event(*records),
            make_context(store=store, orders=orders, signing_secret=DEFAULT_SECRET),
        )
        expected = empty_result()
        expected.update(processed=1, delivered=1, failed=5)
        expected["permanentItemFailures"] = [
            failure_entry("msg-bad-json", "invalid_body"),
            failure_entry("msg-not-object", "invalid_body"),
            failure_entry("msg-missing-field", "invalid_field", "pe-missing-field"),
            failure_entry(
                "msg-blank-carrier", "invalid_field", "pe-blank-carrier"
            ),
            failure_entry("msg-bad-event-id", "invalid_field", "pe-bad-event-id"),
        ]
        self.assertEqual(result, expected)
        self.assertEqual(
            orders.calls,
            [
                {
                    "tracking_no": "SF-GOOD",
                    "status": "delivered",
                    "occurred_at": "2026-02-01T00:00:00Z",
                    "provider_event_id": "pe-good",
                }
            ],
        )
        self.assertEqual(store.claim_calls, ["pe-good"])
        self.assertEqual(store.claimed, {"pe-good"})

    def test_unknown_status_and_invalid_time_partial_failure(self) -> None:
        good = signed_record(
            "msg-time-good",
            provider_event_id="pe-time-good",
            tracking_no="SF-TIME-GOOD",
            status="delivered",
            occurred_at="2026-02-01T00:00:00Z",
        )
        unknown_1 = signed_record(
            "msg-unknown-1",
            provider_event_id="pe-unknown-1",
            tracking_no="SF-UNKNOWN-1",
            status="returned",
            occurred_at="2026-02-02T00:00:00Z",
        )
        unknown_2 = signed_record(
            "msg-unknown-2",
            provider_event_id="pe-unknown-2",
            tracking_no="SF-UNKNOWN-2",
            status="in-transit",
            occurred_at="2026-02-02T00:00:00Z",
        )
        naive = signed_record(
            "msg-naive",
            provider_event_id="pe-naive",
            tracking_no="SF-NAIVE",
            status="delivered",
            occurred_at="2026-03-01T10:00:00",
        )
        garbage = signed_record(
            "msg-garbage",
            provider_event_id="pe-garbage",
            tracking_no="SF-GARBAGE",
            status="delivered",
            occurred_at="tomorrow at noon",
        )
        date_only = signed_record(
            "msg-date-only",
            provider_event_id="pe-date-only",
            tracking_no="SF-DATE-ONLY",
            status="delivered",
            occurred_at="2026-03-01",
        )
        store = VerifierStore()
        orders = FakeOrders()
        records = [good, unknown_1, unknown_2, naive, garbage, date_only]
        result = handler(
            make_event(*records),
            make_context(store=store, orders=orders, signing_secret=DEFAULT_SECRET),
        )
        expected = empty_result()
        expected.update(processed=1, delivered=1, failed=5)
        expected["permanentItemFailures"] = [
            failure_entry("msg-unknown-1", "unknown_status", "pe-unknown-1"),
            failure_entry("msg-unknown-2", "unknown_status", "pe-unknown-2"),
            failure_entry("msg-naive", "invalid_occurred_at", "pe-naive"),
            failure_entry("msg-garbage", "invalid_occurred_at", "pe-garbage"),
            failure_entry("msg-date-only", "invalid_occurred_at", "pe-date-only"),
        ]
        self.assertEqual(result, expected)
        self.assertEqual(len(orders.calls), 1)
        self.assertEqual(orders.calls[0]["provider_event_id"], "pe-time-good")
        self.assertEqual(store.claim_calls, ["pe-time-good"])
        self.assertEqual(store.claimed, {"pe-time-good"})

    # ------------------------------------------------------------------
    # Idempotency
    # ------------------------------------------------------------------
    def test_duplicate_within_same_batch(self) -> None:
        first = signed_record(
            "msg-dup-1",
            event_id="evt-dup-1",
            provider_event_id="pe-dup-batch",
            tracking_no="SF-DUP-1",
            status="delivered",
            occurred_at="2026-01-20T00:00:00Z",
        )
        second = signed_record(
            "msg-dup-2",
            event_id="evt-dup-2",
            provider_event_id="pe-dup-batch",
            tracking_no="SF-DUP-2",
            status="exception",
            occurred_at="2026-01-21T00:00:00Z",
        )
        store = VerifierStore()
        orders = FakeOrders()
        result = handler(
            make_event(first, second),
            make_context(store=store, orders=orders, signing_secret=DEFAULT_SECRET),
        )
        expected = empty_result()
        expected.update(processed=1, delivered=1, duplicates=1)
        self.assertEqual(result, expected)
        self.assertEqual(
            orders.calls,
            [
                {
                    "tracking_no": "SF-DUP-1",
                    "status": "delivered",
                    "occurred_at": "2026-01-20T00:00:00Z",
                    "provider_event_id": "pe-dup-batch",
                }
            ],
        )
        self.assertEqual(store.claim_calls, ["pe-dup-batch", "pe-dup-batch"])
        self.assertEqual(store.claimed, {"pe-dup-batch"})
        self.assertEqual(store.release_calls, [])

    def test_duplicate_across_calls(self) -> None:
        store = VerifierStore()
        orders = FakeOrders()
        context = make_context(
            store=store, orders=orders, signing_secret=DEFAULT_SECRET
        )
        first = signed_record(
            "msg-cross-1",
            provider_event_id="pe-cross",
            tracking_no="SF-CROSS-1",
            status="delivered",
            occurred_at="2026-01-22T00:00:00Z",
        )
        second = signed_record(
            "msg-cross-2",
            event_id="evt-cross-2",
            provider_event_id="pe-cross",
            tracking_no="SF-CROSS-2",
            status="in_transit",
            occurred_at="2026-01-23T00:00:00Z",
        )
        result_1 = handler(make_event(first), context)
        expected_1 = empty_result()
        expected_1.update(processed=1, delivered=1)
        self.assertEqual(result_1, expected_1)

        result_2 = handler(make_event(second), context)
        expected_2 = empty_result()
        expected_2["duplicates"] = 1
        self.assertEqual(result_2, expected_2)

        self.assertEqual(len(orders.calls), 1)
        self.assertEqual(orders.calls[0]["provider_event_id"], "pe-cross")
        self.assertEqual(store.claim_calls, ["pe-cross", "pe-cross"])
        self.assertEqual(store.claimed, {"pe-cross"})

    def test_retryable_failure_releases_claim_for_retry(self) -> None:
        orders = scripted_orders([RuntimeError("orders down"), OK_RESPONSE])
        store = VerifierStore()
        context = make_context(
            store=store, orders=orders, signing_secret=DEFAULT_SECRET
        )
        record = signed_record(
            "msg-retry",
            provider_event_id="pe-retry",
            tracking_no="SF-RETRY",
            status="delivered",
            occurred_at="2026-01-24T00:00:00Z",
        )

        result_1 = handler(make_event(record), context)
        expected_1 = empty_result()
        expected_1.update(failed=1, retryable=1)
        expected_1["batchItemFailures"] = [
            failure_entry("msg-retry", "orders_transport_error", "pe-retry")
        ]
        self.assertEqual(result_1, expected_1)
        self.assertEqual(store.claimed, set())
        self.assertEqual(store.release_calls, ["pe-retry"])

        result_2 = handler(make_event(record), context)
        expected_2 = empty_result()
        expected_2.update(processed=1, delivered=1)
        self.assertEqual(result_2, expected_2)
        self.assertEqual(store.claimed, {"pe-retry"})
        self.assertEqual(len(orders.calls), 2)
        self.assertEqual(orders.calls[0], orders.calls[1])

    def test_permanent_failure_releases_claim_for_retry(self) -> None:
        orders = scripted_orders([REJECTED_422_RESPONSE, OK_RESPONSE])
        store = VerifierStore()
        context = make_context(
            store=store, orders=orders, signing_secret=DEFAULT_SECRET
        )
        record = signed_record(
            "msg-perm",
            provider_event_id="pe-perm",
            tracking_no="SF-PERM",
            status="delivered",
            occurred_at="2026-01-24T01:00:00Z",
        )

        result_1 = handler(make_event(record), context)
        expected_1 = empty_result()
        expected_1["failed"] = 1
        expected_1["permanentItemFailures"] = [
            failure_entry("msg-perm", "orders_rejected", "pe-perm")
        ]
        self.assertEqual(result_1, expected_1)
        self.assertEqual(store.claimed, set())
        self.assertEqual(store.release_calls, ["pe-perm"])

        result_2 = handler(make_event(record), context)
        expected_2 = empty_result()
        expected_2.update(processed=1, delivered=1)
        self.assertEqual(result_2, expected_2)
        self.assertEqual(store.claimed, {"pe-perm"})
        self.assertEqual(len(orders.calls), 2)

    # ------------------------------------------------------------------
    # Orders error classification
    # ------------------------------------------------------------------
    def test_orders_429_and_5xx_are_retryable(self) -> None:
        orders = scripted_orders(
            [
                RATE_LIMITED_RESPONSE,
                SERVER_ERROR_RESPONSE,
                {"ok": False, "status": 503, "error": "unavailable"},
            ]
        )
        store = VerifierStore()
        records = [
            signed_record(
                "msg-429",
                provider_event_id="pe-429",
                tracking_no="SF-429",
                status="delivered",
                occurred_at="2026-01-25T00:00:00Z",
            ),
            signed_record(
                "msg-500",
                provider_event_id="pe-500",
                tracking_no="SF-500",
                status="delivered",
                occurred_at="2026-01-25T01:00:00Z",
            ),
            signed_record(
                "msg-503",
                provider_event_id="pe-503",
                tracking_no="SF-503",
                status="delivered",
                occurred_at="2026-01-25T02:00:00Z",
            ),
        ]
        result = handler(
            make_event(*records),
            make_context(store=store, orders=orders, signing_secret=DEFAULT_SECRET),
        )
        expected = empty_result()
        expected.update(failed=3, retryable=3)
        expected["batchItemFailures"] = [
            failure_entry("msg-429", "orders_rate_limited", "pe-429"),
            failure_entry("msg-500", "orders_server_error", "pe-500"),
            failure_entry("msg-503", "orders_server_error", "pe-503"),
        ]
        self.assertEqual(result, expected)
        self.assertEqual(store.claimed, set())
        self.assertEqual(store.release_calls, ["pe-429", "pe-500", "pe-503"])
        self.assertEqual(len(orders.calls), 3)

    def test_orders_transport_and_malformed_are_retryable(self) -> None:
        orders = scripted_orders(
            [
                TimeoutError("orders timed out"),
                None,
                {"ok": False, "status": 200, "entry_id": "entry-x"},
                {"ok": True, "status": 200},
                {"ok": True, "status": 200, "entry_id": "   "},
                {"ok": True, "status": "200", "entry_id": "entry-x"},
                {"ok": False, "status": 302},
            ]
        )
        store = VerifierStore()
        pids = [
            "pe-exc",
            "pe-none",
            "pe-okfalse-2xx",
            "pe-missing-entry",
            "pe-empty-entry",
            "pe-bad-status-type",
            "pe-302",
        ]
        message_ids = [
            "msg-exc",
            "msg-none",
            "msg-okfalse-2xx",
            "msg-missing-entry",
            "msg-empty-entry",
            "msg-bad-status-type",
            "msg-302",
        ]
        records = [
            signed_record(
                message_id,
                provider_event_id=pid,
                tracking_no=f"SF-{index}",
                status="delivered",
                occurred_at=f"2026-01-26T0{index}:00:00Z",
            )
            for index, (message_id, pid) in enumerate(zip(message_ids, pids))
        ]
        result = handler(
            make_event(*records),
            make_context(store=store, orders=orders, signing_secret=DEFAULT_SECRET),
        )
        expected = empty_result()
        expected.update(failed=7, retryable=7)
        errors = [
            "orders_transport_error",
            "orders_malformed_response",
            "orders_malformed_response",
            "orders_missing_entry_id",
            "orders_missing_entry_id",
            "orders_malformed_response",
            "orders_malformed_response",
        ]
        expected["batchItemFailures"] = [
            failure_entry(message_id, error, pid)
            for message_id, error, pid in zip(message_ids, errors, pids)
        ]
        self.assertEqual(result, expected)
        self.assertEqual(store.claimed, set())
        self.assertEqual(store.release_calls, pids)
        self.assertEqual(len(orders.calls), 7)

    def test_orders_other_4xx_are_permanent(self) -> None:
        orders = scripted_orders(
            [
                REJECTED_RESPONSE,
                {"ok": False, "status": 404, "error": "not_found"},
                REJECTED_422_RESPONSE,
            ]
        )
        store = VerifierStore()
        records = [
            signed_record(
                "msg-400",
                provider_event_id="pe-400",
                tracking_no="SF-400",
                status="in_transit",
                occurred_at="2026-01-27T00:00:00Z",
            ),
            signed_record(
                "msg-404",
                provider_event_id="pe-404",
                tracking_no="SF-404",
                status="in_transit",
                occurred_at="2026-01-27T01:00:00Z",
            ),
            signed_record(
                "msg-422",
                provider_event_id="pe-422",
                tracking_no="SF-422",
                status="in_transit",
                occurred_at="2026-01-27T02:00:00Z",
            ),
        ]
        result = handler(
            make_event(*records),
            make_context(store=store, orders=orders, signing_secret=DEFAULT_SECRET),
        )
        expected = empty_result()
        expected["failed"] = 3
        expected["permanentItemFailures"] = [
            failure_entry("msg-400", "orders_rejected", "pe-400"),
            failure_entry("msg-404", "orders_rejected", "pe-404"),
            failure_entry("msg-422", "orders_rejected", "pe-422"),
        ]
        self.assertEqual(result, expected)
        self.assertEqual(store.claimed, set())
        self.assertEqual(store.release_calls, ["pe-400", "pe-404", "pe-422"])
        self.assertEqual(len(orders.calls), 3)

    def test_mixed_batch_counters_and_failure_lists(self) -> None:
        orders = scripted_orders(
            [
                OK_RESPONSE,
                ALREADY_EXISTS_RESPONSE,
                RATE_LIMITED_RESPONSE,
                REJECTED_RESPONSE,
                SERVER_ERROR_RESPONSE,
                OK_RESPONSE,
            ]
        )
        store = VerifierStore()
        records = [
            signed_record(
                "msg-ok",
                provider_event_id="pe-mix-ok",
                tracking_no="SF-MIX-01",
                status="delivered",
                occurred_at="2026-01-01T00:00:00Z",
            ),
            signed_record(
                "msg-409",
                provider_event_id="pe-mix-409",
                tracking_no="SF-MIX-02",
                status="out_for_delivery",
                occurred_at="2026-01-02T00:00:00Z",
            ),
            signed_record(
                "msg-dup",
                event_id="evt-mix-dup",
                provider_event_id="pe-mix-ok",
                tracking_no="SF-MIX-03",
                status="delivered",
                occurred_at="2026-01-01T01:00:00Z",
            ),
            signed_record(
                "msg-429",
                provider_event_id="pe-mix-429",
                tracking_no="SF-MIX-04",
                status="exception",
                occurred_at="2026-01-03T00:00:00Z",
            ),
            signed_record(
                "msg-400",
                provider_event_id="pe-mix-400",
                tracking_no="SF-MIX-05",
                status="in_transit",
                occurred_at="2026-01-04T00:00:00Z",
            ),
            signed_record(
                "msg-unknown",
                provider_event_id="pe-mix-unknown",
                tracking_no="SF-MIX-06",
                status="returned",
                occurred_at="2026-01-05T00:00:00Z",
            ),
            signed_record(
                "msg-badsig",
                provider_event_id="pe-mix-badsig",
                tracking_no="SF-MIX-07",
                status="delivered",
                occurred_at="2026-01-06T00:00:00Z",
                signature="0" * 64,
            ),
            raw_record("msg-badbody", "{"),
            signed_record(
                "msg-500",
                provider_event_id="pe-mix-500",
                tracking_no="SF-MIX-09",
                status="delivered",
                occurred_at="2026-01-07T00:00:00Z",
            ),
            signed_record(
                "msg-ok2",
                provider_event_id="pe-mix-ok2",
                tracking_no="SF-MIX-10",
                status="delivered",
                occurred_at="2026-01-08T00:00:00Z",
            ),
        ]
        result = handler(
            make_event(*records),
            make_context(store=store, orders=orders, signing_secret=DEFAULT_SECRET),
        )
        expected = empty_result()
        expected.update(
            processed=3,
            delivered=2,
            duplicates=1,
            failed=6,
            retryable=2,
            already_exists=1,
        )
        expected["batchItemFailures"] = [
            failure_entry("msg-429", "orders_rate_limited", "pe-mix-429"),
            failure_entry("msg-500", "orders_server_error", "pe-mix-500"),
        ]
        expected["permanentItemFailures"] = [
            failure_entry("msg-400", "orders_rejected", "pe-mix-400"),
            failure_entry("msg-unknown", "unknown_status", "pe-mix-unknown"),
            failure_entry("msg-badsig", "invalid_signature", "pe-mix-badsig"),
            failure_entry("msg-badbody", "invalid_body"),
        ]
        self.assertEqual(result, expected)
        self.assertEqual(
            orders.calls,
            [
                {
                    "tracking_no": "SF-MIX-01",
                    "status": "delivered",
                    "occurred_at": "2026-01-01T00:00:00Z",
                    "provider_event_id": "pe-mix-ok",
                },
                {
                    "tracking_no": "SF-MIX-02",
                    "status": "out_for_delivery",
                    "occurred_at": "2026-01-02T00:00:00Z",
                    "provider_event_id": "pe-mix-409",
                },
                {
                    "tracking_no": "SF-MIX-04",
                    "status": "exception",
                    "occurred_at": "2026-01-03T00:00:00Z",
                    "provider_event_id": "pe-mix-429",
                },
                {
                    "tracking_no": "SF-MIX-05",
                    "status": "in_transit",
                    "occurred_at": "2026-01-04T00:00:00Z",
                    "provider_event_id": "pe-mix-400",
                },
                {
                    "tracking_no": "SF-MIX-09",
                    "status": "delivered",
                    "occurred_at": "2026-01-07T00:00:00Z",
                    "provider_event_id": "pe-mix-500",
                },
                {
                    "tracking_no": "SF-MIX-10",
                    "status": "delivered",
                    "occurred_at": "2026-01-08T00:00:00Z",
                    "provider_event_id": "pe-mix-ok2",
                },
            ],
        )
        self.assertEqual(
            store.claim_calls,
            [
                "pe-mix-ok",
                "pe-mix-409",
                "pe-mix-ok",
                "pe-mix-429",
                "pe-mix-400",
                "pe-mix-500",
                "pe-mix-ok2",
            ],
        )
        self.assertEqual(store.release_calls, ["pe-mix-429", "pe-mix-400", "pe-mix-500"])
        self.assertEqual(store.claimed, {"pe-mix-ok", "pe-mix-409", "pe-mix-ok2"})

    # ------------------------------------------------------------------
    # Context defaults and configuration validation
    # ------------------------------------------------------------------
    def test_default_signing_secret_missing_or_none(self) -> None:
        record_a = signed_record(
            "msg-def-a",
            provider_event_id="pe-def-a",
            tracking_no="SF-DEF-A",
            status="delivered",
            occurred_at="2026-02-01T00:00:00Z",
        )
        orders_a = FakeOrders()
        result_a = handler(
            make_event(record_a),
            make_context(store=VerifierStore(), orders=orders_a),
        )
        expected_a = empty_result()
        expected_a.update(processed=1, delivered=1)
        self.assertEqual(result_a, expected_a)
        self.assertEqual(len(orders_a.calls), 1)

        record_b = signed_record(
            "msg-def-b",
            provider_event_id="pe-def-b",
            tracking_no="SF-DEF-B",
            status="delivered",
            occurred_at="2026-02-01T01:00:00Z",
        )
        orders_b = FakeOrders()
        result_b = handler(
            make_event(record_b),
            make_context(
                store=VerifierStore(),
                orders=orders_b,
                signing_secret=None,
            ),
        )
        expected_b = empty_result()
        expected_b.update(processed=1, delivered=1)
        self.assertEqual(result_b, expected_b)
        self.assertEqual(len(orders_b.calls), 1)

        record_c = signed_record(
            "msg-explicit-mismatch",
            provider_event_id="pe-explicit-mismatch",
            tracking_no="SF-EXPLICIT",
            status="delivered",
            occurred_at="2026-02-01T02:00:00Z",
        )
        orders_c = FakeOrders()
        store_c = VerifierStore()
        result_c = handler(
            make_event(record_c),
            make_context(
                store=store_c,
                orders=orders_c,
                signing_secret="some-other-secret",
            ),
        )
        expected_c = empty_result()
        expected_c["failed"] = 1
        expected_c["permanentItemFailures"] = [
            failure_entry(
                "msg-explicit-mismatch",
                "invalid_signature",
                "pe-explicit-mismatch",
            )
        ]
        self.assertEqual(result_c, expected_c)
        self.assertEqual(orders_c.calls, [])
        self.assertEqual(store_c.claim_calls, [])

    def test_invalid_signing_secret_configuration(self) -> None:
        record = signed_record(
            "msg-bad-secret",
            provider_event_id="pe-bad-secret",
            tracking_no="SF-BAD-SECRET",
        )
        for bad_secret in ("", 123, b"secret", object()):
            with self.subTest(secret=bad_secret):
                store = VerifierStore()
                orders = FakeOrders()
                result = handler(
                    make_event(record),
                    make_context(
                        store=store,
                        orders=orders,
                        signing_secret=bad_secret,
                    ),
                )
                expected = empty_result()
                expected["failed"] = 1
                expected["permanentItemFailures"] = [
                    failure_entry("msg-bad-secret", "invalid_signing_secret")
                ]
                self.assertEqual(result, expected)
                self.assertEqual(orders.calls, [])
                self.assertEqual(store.claim_calls, [])

    def test_missing_orders_configuration_and_none_context(self) -> None:
        record = signed_record(
            "msg-no-orders",
            provider_event_id="pe-no-orders",
            tracking_no="SF-NO-ORDERS",
        )
        expected = empty_result()
        expected["failed"] = 1
        expected["permanentItemFailures"] = [
            failure_entry("msg-no-orders", "orders_unavailable")
        ]

        store_missing = VerifierStore()
        result_missing = handler(
            make_event(record), make_context(store=store_missing)
        )
        self.assertEqual(result_missing, expected)
        self.assertEqual(store_missing.claim_calls, [])

        store_none = VerifierStore()
        result_none_attr = handler(
            make_event(record),
            make_context(store=store_none, orders=None),
        )
        self.assertEqual(result_none_attr, expected)
        self.assertEqual(store_none.claim_calls, [])

        result_none_context = handler(make_event(record), None)
        self.assertEqual(result_none_context, expected)
        self.assertEqual(handler({"Records": []}, None), empty_result())

    def test_default_store_when_missing_or_none(self) -> None:
        record_a = signed_record(
            "msg-store-a",
            event_id="evt-store-a",
            provider_event_id="pe-default-store-missing-20855",
            tracking_no="SF-STORE-A",
            status="delivered",
            occurred_at="2026-02-02T00:00:00Z",
        )
        orders_a = FakeOrders()
        context_a = make_context(orders=orders_a, signing_secret=DEFAULT_SECRET)
        expected_first = empty_result()
        expected_first.update(processed=1, delivered=1)
        self.assertEqual(handler(make_event(record_a), context_a), expected_first)
        expected_second = empty_result()
        expected_second["duplicates"] = 1
        self.assertEqual(handler(make_event(record_a), context_a), expected_second)
        self.assertEqual(len(orders_a.calls), 1)

        record_b = signed_record(
            "msg-store-b",
            event_id="evt-store-b",
            provider_event_id="pe-default-store-none-20855",
            tracking_no="SF-STORE-B",
            status="delivered",
            occurred_at="2026-02-02T01:00:00Z",
        )
        orders_b = FakeOrders()
        context_b = make_context(
            store=None, orders=orders_b, signing_secret=DEFAULT_SECRET
        )
        self.assertEqual(handler(make_event(record_b), context_b), expected_first)
        self.assertEqual(handler(make_event(record_b), context_b), expected_second)
        self.assertEqual(len(orders_b.calls), 1)

    # ------------------------------------------------------------------
    # Reconcile
    # ------------------------------------------------------------------
    def test_reconcile_single_page_and_normalization(self) -> None:
        carrier = FakeCarrier(
            {
                None: {
                    "items": [
                        {"status": " In_Transit "},
                        {"status": "DELIVERED"},
                        {"status": "Pending"},
                        {"status": "delivered "},
                    ],
                    "next_page_token": None,
                }
            }
        )
        result = reconcile(
            {"tracking_no": "SF-RECON-1", "page_size": 10},
            make_context(carrier=carrier),
        )
        self.assertEqual(
            result,
            {
                "pages": 1,
                "count": 4,
                "status_counts": {
                    "in_transit": 1,
                    "delivered": 2,
                    "pending": 1,
                },
                "tracking_no": "SF-RECON-1",
            },
        )
        self.assertEqual(
            carrier.calls,
            [{"tracking_no": "SF-RECON-1", "page_size": 10, "page_token": None}],
        )

    def test_reconcile_default_page_size_and_context_validation(self) -> None:
        carrier = FakeCarrier({None: {"items": [], "next_page_token": None}})
        result = reconcile(
            {"tracking_no": "SF-DEFAULT"}, make_context(carrier=carrier)
        )
        self.assertEqual(
            result,
            {
                "pages": 1,
                "count": 0,
                "status_counts": {},
                "tracking_no": "SF-DEFAULT",
            },
        )
        self.assertEqual(carrier.calls[0]["page_size"], 50)

        for size in (1, 100):
            boundary_carrier = FakeCarrier(
                {None: {"items": [], "next_page_token": None}}
            )
            reconcile(
                {"tracking_no": "SF-BOUND", "page_size": size},
                make_context(carrier=boundary_carrier),
            )
            self.assertEqual(boundary_carrier.calls[0]["page_size"], size)

        bad_events = [
            None,
            [],
            "x",
            {},
            {"page_size": 10},
            {"tracking_no": ""},
            {"tracking_no": "   "},
            {"tracking_no": 123, "page_size": 10},
            {"tracking_no": "SF", "page_size": 0},
            {"tracking_no": "SF", "page_size": 101},
            {"tracking_no": "SF", "page_size": "10"},
            {"tracking_no": "SF", "page_size": True},
            {"tracking_no": "SF", "page_size": None},
            {"tracking_no": "SF", "page_size": 1.5},
        ]
        for bad_event in bad_events:
            with self.subTest(event=bad_event):
                with self.assertRaises(ValueError):
                    reconcile(
                        bad_event,
                        make_context(
                            carrier=FakeCarrier(
                                {None: {"items": [], "next_page_token": None}}
                            )
                        ),
                    )

        valid_event = {"tracking_no": "SF", "page_size": 10}
        bad_contexts = [
            None,
            make_context(),
            make_context(carrier=None),
            make_context(carrier=object()),
            make_context(
                orders=FakeOrders(), signing_secret=DEFAULT_SECRET
            ),
        ]
        for context in bad_contexts:
            with self.subTest(context=context):
                with self.assertRaises(ValueError):
                    reconcile(valid_event, context)

    def test_reconcile_multi_page_follows_tokens(self) -> None:
        pages = {
            None: {
                "items": [{"status": "in_transit"}, {"status": "out_for_delivery"}],
                "next_page_token": "tok-a",
            },
            "tok-a": {
                "items": [{"status": "delivered"}],
                "next_page_token": "tok-b",
            },
            "tok-b": {
                "items": [
                    {"status": "delivered"},
                    {"status": "exception"},
                    {"status": "in_transit"},
                ],
                "next_page_token": None,
            },
        }
        carrier = FakeCarrier(pages)
        result = reconcile(
            {"tracking_no": "SF-MULTI", "page_size": 2},
            make_context(carrier=carrier),
        )
        self.assertEqual(
            result,
            {
                "pages": 3,
                "count": 6,
                "status_counts": {
                    "in_transit": 2,
                    "out_for_delivery": 1,
                    "delivered": 2,
                    "exception": 1,
                },
                "tracking_no": "SF-MULTI",
            },
        )
        self.assertEqual(
            carrier.calls,
            [
                {"tracking_no": "SF-MULTI", "page_size": 2, "page_token": None},
                {"tracking_no": "SF-MULTI", "page_size": 2, "page_token": "tok-a"},
                {"tracking_no": "SF-MULTI", "page_size": 2, "page_token": "tok-b"},
            ],
        )

    def test_reconcile_token_cycle_and_malformed_pages(self) -> None:
        event = {"tracking_no": "SF-ERR", "page_size": 10}

        cycle_carrier = FakeCarrier(
            {
                None: {"items": [], "next_page_token": "a"},
                "a": {"items": [], "next_page_token": "b"},
                "b": {"items": [], "next_page_token": "a"},
            }
        )
        with self.assertRaises(ValueError):
            reconcile(event, make_context(carrier=cycle_carrier))
        self.assertEqual(len(cycle_carrier.calls), 3)

        self_loop_carrier = FakeCarrier(
            {
                None: {"items": [], "next_page_token": "loop"},
                "loop": {"items": [], "next_page_token": "loop"},
            }
        )
        with self.assertRaises(ValueError):
            reconcile(event, make_context(carrier=self_loop_carrier))
        self.assertEqual(len(self_loop_carrier.calls), 2)

        malformed_pages = [
            None,
            [],
            "page",
            {},
            {"items": []},
            {"next_page_token": None},
            {"items": "not-a-list", "next_page_token": None},
            {"items": [], "next_page_token": 123},
            {"items": [], "next_page_token": ""},
            {"items": [], "next_page_token": True},
            {"items": ["not-a-dict"], "next_page_token": None},
            {"items": [{}], "next_page_token": None},
            {"items": [{"status": 123}], "next_page_token": None},
            {"items": [{"status": "   "}], "next_page_token": None},
        ]
        for page in malformed_pages:
            with self.subTest(page=page):
                carrier = FakeCarrier({None: page})
                with self.assertRaises(ValueError):
                    reconcile(event, make_context(carrier=carrier))

    def test_reconcile_carrier_exception_propagates(self) -> None:
        class CarrierDown(RuntimeError):
            pass

        class PageTwoBoom(RuntimeError):
            pass

        carrier = FakeCarrier({}, error=CarrierDown("carrier unavailable"))
        with self.assertRaises(CarrierDown) as caught:
            reconcile(
                {"tracking_no": "SF-EXC", "page_size": 10},
                make_context(carrier=carrier),
            )
        self.assertEqual(str(caught.exception), "carrier unavailable")
        self.assertEqual(len(carrier.calls), 1)

        carrier_2 = FakeCarrier(
            {
                None: {
                    "items": [{"status": "in_transit"}],
                    "next_page_token": "t2",
                },
                "t2": PageTwoBoom("page 2 failed"),
            }
        )
        with self.assertRaises(PageTwoBoom) as caught_2:
            reconcile(
                {"tracking_no": "SF-EXC", "page_size": 10},
                make_context(carrier=carrier_2),
            )
        self.assertEqual(str(caught_2.exception), "page 2 failed")
        self.assertEqual(
            [call["page_token"] for call in carrier_2.calls], [None, "t2"]
        )

    # ------------------------------------------------------------------
    # Randomized oracle comparisons
    # ------------------------------------------------------------------
    def _random_record(
        self, rng: random.Random, message_id: str, pid: str, *, allow_invalid: bool
    ) -> dict:
        fields = base_fields(
            event_id=f"evt-{message_id}",
            provider_event_id=pid,
            tracking_no=f"SF{rng.randrange(1_000_000_000, 10_000_000_000)}",
            carrier_code=rng.choice(["SF", "YTO", "ZTO", "JD"]),
            status=random_raw_status(rng, rng.choice(ALLOWED_STATUSES)),
            occurred_at=random_time(rng),
        )
        if not allow_invalid or rng.random() < 0.72:
            return signed_record(message_id, **fields)

        kind = rng.choice(
            [
                "bad_signature",
                "unknown_status",
                "naive_time",
                "missing_field",
                "bad_json",
                "non_object_json",
            ]
        )
        if kind == "bad_signature":
            return record_from_fields(
                message_id, fields, signature="0" * 64
            )
        if kind == "unknown_status":
            fields["status"] = rng.choice(["returned", "pending", "in-transit"])
            return signed_record(message_id, **fields)
        if kind == "naive_time":
            fields["occurred_at"] = "2026-03-01T10:00:00"
            return signed_record(message_id, **fields)
        if kind == "missing_field":
            signature = sign_fields(fields)
            payload = dict(fields)
            payload["signature"] = signature
            payload.pop("carrier_code")
            return record_from_fields(
                message_id, payload, signature=signature
            )
        if kind == "bad_json":
            return raw_record(message_id, '{"event_id": "broken"')
        return raw_record(message_id, "[1, 2, 3]")

    def test_random_mixed_batches_match_oracle(self) -> None:
        rng = random.Random(20855)
        pids = [f"pe-rnd-{index:03d}" for index in range(36)]
        plans = {
            pid: (
                PLAN_NAMES[index]
                if index < len(PLAN_NAMES)
                else rng.choice(PLAN_NAMES)
            )
            for index, pid in enumerate(pids)
        }

        records_1 = []
        used_1: list[str] = []
        for index in range(18):
            if index < 8:
                pid = pids[index]
            else:
                pid = rng.choice(pids[:24])
            if used_1 and rng.random() < 0.2:
                pid = rng.choice(used_1)
            used_1.append(pid)
            records_1.append(
                self._random_record(
                    rng,
                    f"msg-r1-{index:02d}",
                    pid,
                    allow_invalid=(index >= 8),
                )
            )

        records_2 = []
        used_2: list[str] = []
        for index in range(14):
            if index < 4:
                pid = rng.choice(used_1)
            elif index < 10:
                pid = rng.choice(pids[24:])
            else:
                pid = rng.choice(pids[:24])
            if used_2 and rng.random() < 0.2:
                pid = rng.choice(used_2)
            used_2.append(pid)
            records_2.append(
                self._random_record(
                    rng,
                    f"msg-r2-{index:02d}",
                    pid,
                    allow_invalid=(index >= 8),
                )
            )

        store = VerifierStore()
        orders = plan_orders(plans)
        oracle = HandlerOracle(secret=DEFAULT_SECRET, plans=plans)
        context = make_context(
            store=store, orders=orders, signing_secret=DEFAULT_SECRET
        )

        for event, records in (
            (make_event(*records_1), records_1),
            (make_event(*records_2), records_2),
        ):
            actual = handler(event, context)
            expected = oracle.run(event)
            self.assertEqual(actual, expected)
            self.assertEqual(orders.calls, oracle.orders_calls)
            self.assertEqual(store.claimed, oracle.claimed)
            self.assertEqual(
                actual["processed"] + actual["duplicates"] + actual["failed"],
                len(records),
            )
            self.assertEqual(
                actual["failed"],
                actual["retryable"] + len(actual["permanentItemFailures"]),
            )
            self.assertEqual(
                actual["retryable"], len(actual["batchItemFailures"])
            )

    def test_random_reconcile_pagination_matches_oracle(self) -> None:
        rng = random.Random(20855)
        tracking_no = "SF-RANDOM-0001"
        page_size = rng.randint(1, 25)
        page_count = rng.randint(2, 6)
        tokens = [f"tok-{index}" for index in range(1, page_count)]
        status_pool = [
            "in_transit",
            "out_for_delivery",
            "delivered",
            "exception",
            "pending",
            "returned",
        ]
        pages = {}
        counts: dict[str, int] = {}
        total = 0
        token = None
        for page_index in range(page_count):
            next_token = (
                tokens[page_index] if page_index < page_count - 1 else None
            )
            items = []
            for _ in range(rng.randint(0, 7)):
                normalized = rng.choice(status_pool)
                raw = normalized
                variant = rng.randrange(3)
                if variant == 1:
                    raw = normalized.upper()
                elif variant == 2:
                    raw = " " + normalized + " "
                items.append(
                    {
                        "status": raw,
                        "occurred_at": "2026-01-01T00:00:00Z",
                    }
                )
                counts[normalized] = counts.get(normalized, 0) + 1
                total += 1
            pages[token] = {"items": items, "next_page_token": next_token}
            token = next_token

        carrier = FakeCarrier(pages)
        result = reconcile(
            {"tracking_no": tracking_no, "page_size": page_size},
            make_context(carrier=carrier),
        )
        self.assertEqual(
            result,
            {
                "pages": page_count,
                "count": total,
                "status_counts": counts,
                "tracking_no": tracking_no,
            },
        )
        expected_calls = []
        token = None
        for page_index in range(page_count):
            expected_calls.append(
                {
                    "tracking_no": tracking_no,
                    "page_size": page_size,
                    "page_token": token,
                }
            )
            token = (
                tokens[page_index] if page_index < page_count - 1 else None
            )
        self.assertEqual(carrier.calls, expected_calls)


if __name__ == "__main__":
    unittest.main()
