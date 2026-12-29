"""In-memory stand-in for the carrier tracking API (demo only).

The production protocol is::

    list_tracks(tracking_no, page_size, page_token=None)
        -> {"items": [...], "next_page_token": str | None}

Demo pages are supplied by the caller as a mapping ``{page_token: page}``,
where the first page uses ``None`` as its token.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any


class InMemoryCarrier:
    """Tiny in-memory carrier service used by the offline demo."""

    def __init__(
        self,
        pages_by_tracking: Mapping[str, Mapping[str | None, Mapping[str, Any]] | Callable[[str | None], Mapping[str, Any]]] | None = None,
    ) -> None:
        self._pages = dict(pages_by_tracking or {})

    def list_tracks(
        self,
        tracking_no: str,
        page_size: int,
        page_token: str | None = None,
    ) -> dict[str, Any]:
        pages = self._pages.get(tracking_no)
        if pages is None:
            return {"items": [], "next_page_token": None}
        if callable(pages):
            page = pages(page_token)
            return {
                "items": list(page.get("items", [])),
                "next_page_token": page.get("next_page_token"),
            }
        page = pages.get(page_token)
        if page is None:
            return {"items": [], "next_page_token": None}
        return {
            "items": list(page.get("items", [])),
            "next_page_token": page.get("next_page_token"),
        }
