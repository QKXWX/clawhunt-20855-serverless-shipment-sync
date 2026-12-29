"""Offline demo for the shipment_sync workspace.

Run from anywhere with::

    python workspace/run_demo.py

It loads the two sample events from ``workspace/examples/``, runs them against
the in-memory demo services and prints the JSON results. The signing secret is
the published demo/test value from ``shipment_sync.config``.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from shipment_sync.carrier import InMemoryCarrier
from shipment_sync.config import DEFAULT_SIGNING_SECRET
from shipment_sync.handler import handler, reconcile
from shipment_sync.orders import InMemoryOrders
from shipment_sync.store import InMemoryStore

EXAMPLES = Path(__file__).resolve().parent / "examples"


def main() -> None:
    callback_event = json.loads((EXAMPLES / "callback_batch.json").read_text(encoding="utf-8"))
    reconcile_event = json.loads((EXAMPLES / "reconcile_event.json").read_text(encoding="utf-8"))

    context = SimpleNamespace(
        store=InMemoryStore(),
        orders=InMemoryOrders(),
        carrier=InMemoryCarrier(
            {
                "SF1000000001": {
                    None: {
                        "items": [
                            {"status": "in_transit", "occurred_at": "2026-01-15T08:30:00Z"},
                            {"status": "out_for_delivery", "occurred_at": "2026-01-16T07:45:00Z"},
                        ],
                        "next_page_token": None,
                    }
                }
            }
        ),
        signing_secret=DEFAULT_SIGNING_SECRET,
    )

    output = {
        "callback_result": handler(callback_event, context),
        "reconcile_result": reconcile(reconcile_event, context),
    }
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
