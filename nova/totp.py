"""RFC 6238 TOTP and base32 helpers, implemented with the standard library.

A dedicated TOTP dependency is not installed on this device. This module is
small, uses only HMAC-SHA1 as specified by RFC 4226/6238, and is exercised
against the published test vectors in ``tests/test_totp.py``.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote

DIGITS = 6
PERIOD = 30


class TOTPError(ValueError):
    pass


def generate_secret(num_bytes: int = 20) -> str:
    """Return a new base32 secret without padding (160 bits by default)."""
    return base64.b32encode(secrets.token_bytes(num_bytes)).decode("ascii").rstrip("=")


def normalize_secret(secret: str) -> str:
    return "".join((secret or "").split()).upper().rstrip("=")


def decode_secret(secret: str) -> bytes:
    value = normalize_secret(secret)
    if not value:
        raise TOTPError("empty secret")
    padding = "=" * (-len(value) % 8)
    try:
        raw = base64.b32decode(value + padding, casefold=True)
    except Exception as exc:  # noqa: BLE001 - convert to a safe error
        raise TOTPError("invalid secret") from exc
    if len(raw) < 10:
        raise TOTPError("secret too short")
    return raw


def _hotp(secret: bytes, counter: int) -> str:
    message = struct.pack(">Q", counter)
    digest = hmac.new(secret, message, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    binary = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return f"{binary % (10 ** DIGITS):0{DIGITS}d}"


def step_at(timestamp: float | None = None, period: int = PERIOD) -> int:
    return int((time.time() if timestamp is None else timestamp) // period)


def code_at(secret: str, timestamp: float | None = None, period: int = PERIOD) -> str:
    return _hotp(decode_secret(secret), step_at(timestamp, period))


def verify(
    secret: str,
    code: str,
    timestamp: float | None = None,
    window: int = 1,
    period: int = PERIOD,
    minimum_step: int = 0,
) -> int | None:
    """Return the matched counter step, or None.

    ``minimum_step`` lets the caller reject replay of a previously accepted
    counter. A window of ±1 tolerates small clock skew.
    """

    supplied = "".join((code or "").split())
    if len(supplied) != DIGITS or not supplied.isdigit():
        return None
    raw = decode_secret(secret)
    current = step_at(timestamp, period)
    matched: int | None = None
    for offset in range(-window, window + 1):
        step = current + offset
        if step < 0 or step <= minimum_step:
            continue
        candidate = _hotp(raw, step)
        if hmac.compare_digest(candidate, supplied):
            matched = step if matched is None else max(matched, step)
    return matched


def provisioning_uri(secret: str, account_name: str, issuer: str = "NOVA AI Studios") -> str:
    label = quote(f"{issuer}:{account_name}", safe="")
    params = (
        f"secret={normalize_secret(secret)}"
        f"&issuer={quote(issuer, safe='')}"
        f"&algorithm=SHA1&digits={DIGITS}&period={PERIOD}"
    )
    return f"otpauth://totp/{label}?{params}"


def group_secret(secret: str, size: int = 4) -> str:
    value = normalize_secret(secret)
    return " ".join(value[i : i + size] for i in range(0, len(value), size))
