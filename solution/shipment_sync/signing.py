"""Provider callback signature helpers (HMAC-SHA256, lowercase hex)."""

from __future__ import annotations

import hashlib
import hmac

from .config import SIGNATURE_FIELDS

_HEX_DIGITS = frozenset("0123456789abcdefABCDEF")


def canonical_payload(fields: dict) -> str:
    """Join the six raw fields with newlines, in the contractual order."""

    return "\n".join(fields[name] for name in SIGNATURE_FIELDS)


def compute_signature(fields: dict, secret: str) -> str:
    message = canonical_payload(fields).encode("utf-8")
    return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


def verify_signature(fields: dict, signature: object, secret: str) -> bool:
    """Return True only for a 64-character hex digest matching the payload.

    Upper- and lower-case hex digits are both accepted; comparison is
    constant-time. Raw field values are never trimmed or case-folded.
    """

    if not isinstance(signature, str) or len(signature) != 64:
        return False
    if any(char not in _HEX_DIGITS for char in signature):
        return False
    expected = compute_signature(fields, secret)
    return hmac.compare_digest(expected, signature.lower())
