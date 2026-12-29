"""Timestamp normalisation for carrier callbacks."""

from __future__ import annotations

from datetime import datetime, timezone


def normalize_occurred_at(value: str) -> str:
    """Normalise a timezone-aware ISO-8601 timestamp to UTC whole seconds.

    Fractional seconds are truncated (not rounded). Naive timestamps, date-only
    values and malformed strings raise ``ValueError``.
    """

    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("occurred_at is not a valid ISO-8601 timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("occurred_at must include a timezone offset")
    try:
        utc = parsed.astimezone(timezone.utc).replace(microsecond=0)
    except (OverflowError, OSError, ValueError) as exc:
        raise ValueError("occurred_at is outside the supported UTC range") from exc
    return (
        f"{utc.year:04d}-{utc.month:02d}-{utc.day:02d}"
        f"T{utc.hour:02d}:{utc.minute:02d}:{utc.second:02d}Z"
    )
