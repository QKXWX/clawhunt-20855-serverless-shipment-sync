"""In-memory provider-event store used by the local demo.

The production protocol is intentionally tiny:

* ``claim_provider_event(provider_event_id) -> bool``
* ``release_provider_event(provider_event_id) -> None``

This demo implementation keeps claims in a set. It is process-local and is not
safe for concurrent use; it exists only so the workspace can be run offline.
"""

from __future__ import annotations


class InMemoryStore:
    """Process-local claim store (demo/test only)."""

    def __init__(self) -> None:
        self._claimed: set[str] = set()

    def claim_provider_event(self, provider_event_id: str) -> bool:
        if provider_event_id in self._claimed:
            return False
        self._claimed.add(provider_event_id)
        return True

    def release_provider_event(self, provider_event_id: str) -> None:
        self._claimed.discard(provider_event_id)

    def claimed_events(self) -> frozenset[str]:
        """Return a read-only snapshot, useful in demos and tests."""

        return frozenset(self._claimed)


_default_store = InMemoryStore()


def get_default_store() -> InMemoryStore:
    """Return the process-wide demo store used when no store is supplied."""

    return _default_store
