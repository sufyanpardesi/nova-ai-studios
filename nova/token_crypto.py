"""Authenticated encryption for sensitive OAuth tokens at rest.

Uses only Python stdlib primitives (HMAC-SHA256 Encrypt-then-MAC with an
HMAC-based keystream). This provides confidentiality and integrity without
external crypto dependencies.

The encryption key is supplied by the owner via NOVA_TOKEN_ENCRYPTION_KEY.
When the key is missing or invalid, encryption/decryption is unavailable and
callers must disable token persistence (never store plaintext).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
from dataclasses import dataclass

VERSION = b"\x01"
NONCE_BYTES = 16
MAC_BYTES = 32
KEY_BYTES = 32


class TokenCryptoError(Exception):
    """Safe error. Never contains secrets or plaintext."""


@dataclass(frozen=True)
class KeyStatus:
    configured: bool
    reason: str


def _b64u_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _b64u_decode(text: str) -> bytes:
    padded = (text or "") + "=" * (-len(text or "") % 4)
    return base64.urlsafe_b64decode(padded.encode("ascii"))


def load_key(raw: str | None) -> bytes | None:
    """Parse a configured key. Returns None when missing/invalid."""
    if raw is None:
        return None
    value = raw.strip()
    if not value:
        return None
    # Accept urlsafe-base64 (preferred) or hex.
    for decoder in (_b64u_decode, bytes.fromhex):
        try:
            key = decoder(value)
        except Exception:
            continue
        if len(key) == KEY_BYTES:
            return key
    # Accept a raw passphrase-like value only if it is long enough by
    # deriving a key; but we need explicit 32-byte key material to avoid
    # weak secrets. Require exact 32-byte decoded material.
    return None


def key_status(raw: str | None) -> KeyStatus:
    if load_key(raw) is not None:
        return KeyStatus(True, "Token encryption key is configured.")
    if raw and str(raw).strip():
        return KeyStatus(
            False,
            "NOVA_TOKEN_ENCRYPTION_KEY is present but invalid. Provide a 32-byte key "
            "encoded as urlsafe base64 (recommended) or hex.",
        )
    return KeyStatus(
        False,
        "NOVA_TOKEN_ENCRYPTION_KEY is not configured. YouTube token storage is disabled "
        "until the owner sets a 32-byte encryption key.",
    )


def generate_key() -> str:
    """Return a new owner-facing key value (urlsafe base64, 32 bytes)."""
    return _b64u_encode(secrets.token_bytes(KEY_BYTES))


def _hkdf(key: bytes, info: bytes, length: int = 32) -> bytes:
    # RFC 5869 HKDF with SHA-256, zero salt (key is already high-entropy).
    salt = b"\x00" * 32
    prk = hmac.new(salt, key, hashlib.sha256).digest()
    out = b""
    block = b""
    counter = 1
    while len(out) < length:
        block = hmac.new(prk, block + info + bytes([counter]), hashlib.sha256).digest()
        out += block
        counter += 1
    return out[:length]


def _keystream(enc_key: bytes, nonce: bytes, length: int) -> bytes:
    out = b""
    counter = 0
    while len(out) < length:
        block = hmac.new(enc_key, nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest()
        out += block
        counter += 1
    return out[:length]


def _xor_bytes(data: bytes, stream: bytes) -> bytes:
    return bytes(a ^ b for a, b in zip(data, stream))


def encrypt(plaintext: str, key: bytes, *, aad: str = "") -> str:
    """Encrypt a UTF-8 string. Returns a versioned urlsafe-base64 token."""
    if not isinstance(plaintext, str):
        raise TokenCryptoError("plaintext must be text")
    plain = plaintext.encode("utf-8")
    nonce = secrets.token_bytes(NONCE_BYTES)
    enc_key = _hkdf(key, b"nova-token-enc-v1")
    mac_key = _hkdf(key, b"nova-token-mac-v1")
    stream = _keystream(enc_key, nonce, len(plain))
    ciphertext = _xor_bytes(plain, stream)
    aad_bytes = (aad or "").encode("utf-8")
    mac_input = VERSION + nonce + len(aad_bytes).to_bytes(2, "big") + aad_bytes + ciphertext
    tag = hmac.new(mac_key, mac_input, hashlib.sha256).digest()
    payload = VERSION + nonce + ciphertext + tag
    return _b64u_encode(payload)


def decrypt(token: str, key: bytes, *, aad: str = "") -> str:
    """Decrypt a token produced by encrypt(). Raises TokenCryptoError on any failure."""
    if not isinstance(token, str) or not token:
        raise TokenCryptoError("missing token")
    try:
        payload = _b64u_decode(token)
    except Exception as exc:
        raise TokenCryptoError("invalid token encoding") from exc
    min_len = 1 + NONCE_BYTES + MAC_BYTES
    if len(payload) < min_len or payload[:1] != VERSION:
        raise TokenCryptoError("unsupported token format")
    nonce = payload[1:1 + NONCE_BYTES]
    tag = payload[-MAC_BYTES:]
    ciphertext = payload[1 + NONCE_BYTES:-MAC_BYTES]
    enc_key = _hkdf(key, b"nova-token-enc-v1")
    mac_key = _hkdf(key, b"nova-token-mac-v1")
    aad_bytes = (aad or "").encode("utf-8")
    mac_input = VERSION + nonce + len(aad_bytes).to_bytes(2, "big") + aad_bytes + ciphertext
    expected = hmac.new(mac_key, mac_input, hashlib.sha256).digest()
    if not hmac.compare_digest(expected, tag):
        raise TokenCryptoError("token integrity check failed")
    stream = _keystream(enc_key, nonce, len(ciphertext))
    plain = _xor_bytes(ciphertext, stream)
    try:
        return plain.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise TokenCryptoError("invalid token payload") from exc
