"""In-memory stand-in for the internal orders API (demo only).

The real orders service exposes::

    update_shipping(tracking_no, status, occurred_at, provider_event_id)
        -> {"ok": bool, "status": int, "entry_id"?: str, ...}

This demo accepts every first write and reports ``409 already_exists`` for a
repeated provider event id.
"""

from __future__ import annotations


class InMemoryOrders:
    """Tiny in-memory orders service used by the offline demo."""

    def __init__(self) -> None:
        self.entries: dict[str, dict[str, str]] = {}

    def update_shipping(
        self,
        tracking_no: str,
        status: str,
        occurred_at: str,
        provider_event_id: str,
    ) -> dict[str, object]:
        if provider_event_id in self.entries:
            return {"ok": False, "status": 409, "error": "already_exists"}
        entry_id = f"entry-{len(self.entries) + 1}"
        self.entries[provider_event_id] = {
            "entry_id": entry_id,
            "tracking_no": tracking_no,
            "status": status,
            "occurred_at": occurred_at,
        }
        return {"ok": True, "status": 200, "entry_id": entry_id}
