"""Google OAuth 2.0 / OpenID Connect implementation (Phase 2).

Security properties:

* Authorization Code flow with PKCE (S256) and a server-side state record.
* A per-attempt ``nonce`` is sent to Google and checked inside the ID token.
* The ID token signature is verified against Google's JWKS using RS256
  (RSA PKCS#1 v1.5 + SHA-256), implemented with the standard library because
  no JWT/cryptography package is installed on this device.
* Issuer, audience, expiry, issued-at and verified-email claims are checked.
* Only ``openid email profile`` scopes are requested. YouTube scopes are not
  requested in Phase 2.

The flow is disabled unless the owner sets credentials **and** explicitly sets
``NOVA_GOOGLE_OAUTH_ENABLED=1``. Tests inject a fake HTTP transport and JWKS;
that proves the logic, not a live Google integration.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

SCOPES = ("openid", "email", "profile")
DEFAULT_AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
DEFAULT_TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
DEFAULT_JWKS_ENDPOINT = "https://www.googleapis.com/oauth2/v3/certs"
MAX_RESPONSE_BYTES = 512 * 1024
_JWKS_CACHE: dict[str, tuple[float, dict]] = {}


class OAuthError(Exception):
    """Safe, user-presentable OAuth failure. Never contains tokens or secrets."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class GoogleStatus:
    configured: bool
    enabled: bool
    phase: int
    reason: str
    redirect_uri: str = ""


def status(config) -> GoogleStatus:
    client_id = bool(config.get("GOOGLE_CLIENT_ID"))
    client_secret = bool(config.get("GOOGLE_CLIENT_SECRET"))
    redirect_uri = (config.get("GOOGLE_REDIRECT_URI") or "").strip()
    configured = client_id and client_secret and bool(redirect_uri)
    flag = bool(config.get("GOOGLE_OAUTH_ENABLED"))

    if flag and configured:
        reason = (
            "Google sign-in is enabled. A real browser redirect/callback with owner "
            "credentials still has to be completed before claiming live integration."
        )
    elif flag and not configured:
        reason = (
            "Google sign-in was requested but client credentials or the redirect URI "
            "are missing. The flow stays disabled."
        )
    elif configured:
        reason = (
            "Google credentials were detected, but Google sign-in is disabled. Set "
            "NOVA_GOOGLE_OAUTH_ENABLED=1 only after the setup checklist is complete."
        )
    else:
        reason = (
            "Google sign-in is not configured. No OAuth client credentials exist in "
            "this project and no request is sent to Google."
        )
    return GoogleStatus(
        configured=configured,
        enabled=bool(flag and configured),
        phase=2,
        reason=reason,
        redirect_uri=redirect_uri,
    )


def new_state() -> str:
    return secrets.token_urlsafe(32)


def new_nonce() -> str:
    return secrets.token_urlsafe(24)


def new_code_verifier() -> str:
    return secrets.token_urlsafe(64)[:96]


def code_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def build_authorization_url(config, state: str, nonce: str, verifier: str) -> str | None:
    current = status(config)
    if not current.enabled:
        return None
    params = {
        "client_id": config["GOOGLE_CLIENT_ID"],
        "redirect_uri": config["GOOGLE_REDIRECT_URI"],
        "response_type": "code",
        "scope": " ".join(SCOPES),
        "state": state,
        "nonce": nonce,
        "code_challenge": code_challenge(verifier),
        "code_challenge_method": "S256",
        "access_type": "online",
        "prompt": "select_account",
    }
    endpoint = config.get("GOOGLE_AUTH_ENDPOINT") or DEFAULT_AUTH_ENDPOINT
    return f"{endpoint}?{urllib.parse.urlencode(params)}"


def exchange_code(config, code: str, verifier: str) -> dict:
    if not code:
        raise OAuthError("missing_code", "Google did not return an authorization code.")
    data = {
        "code": code,
        "client_id": config["GOOGLE_CLIENT_ID"],
        "client_secret": config["GOOGLE_CLIENT_SECRET"],
        "redirect_uri": config["GOOGLE_REDIRECT_URI"],
        "grant_type": "authorization_code",
        "code_verifier": verifier,
    }
    endpoint = config.get("GOOGLE_TOKEN_ENDPOINT") or DEFAULT_TOKEN_ENDPOINT
    try:
        payload = _post_form(config, endpoint, data)
    except OAuthError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise OAuthError(
            "token_unreachable", "Google sign-in could not be completed. Please try again."
        ) from exc
    if not isinstance(payload, dict) or not payload.get("id_token"):
        raise OAuthError(
            "token_response_invalid", "Google returned an incomplete sign-in response."
        )
    return payload


def _post_form(config, url: str, data: dict) -> dict:
    injected = config.get("GOOGLE_HTTP_POST")
    if injected is not None:
        return injected(url, data)
    body = urllib.parse.urlencode(data).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
            "User-Agent": "NOVA-AI-Studios/0.2",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as exc:
        raise OAuthError(
            "token_http_error", "Google rejected the sign-in request."
        ) from exc
    except Exception as exc:  # noqa: BLE001
        raise OAuthError(
            "token_unreachable", "Google sign-in could not be completed. Please try again."
        ) from exc
    if len(raw) > MAX_RESPONSE_BYTES:
        raise OAuthError("token_response_too_large", "Google returned an unexpected response.")
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise OAuthError(
            "token_response_invalid", "Google returned an unreadable sign-in response."
        ) from exc
    if not isinstance(payload, dict):
        raise OAuthError("token_response_invalid", "Google returned an invalid sign-in response.")
    return payload


def _get_json(config, url: str) -> dict:
    injected = config.get("GOOGLE_HTTP_GET")
    if injected is not None:
        return injected(url)
    request = urllib.request.Request(
        url,
        headers={"Accept": "application/json", "User-Agent": "NOVA-AI-Studios/0.2"},
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
    except Exception as exc:  # noqa: BLE001
        raise OAuthError(
            "jwks_unreachable", "Google's signing keys could not be loaded."
        ) from exc
    if len(raw) > MAX_RESPONSE_BYTES:
        raise OAuthError("jwks_too_large", "Google's signing keys response was too large.")
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise OAuthError("jwks_invalid", "Google's signing keys could not be read.") from exc
    if not isinstance(payload, dict):
        raise OAuthError("jwks_invalid", "Google's signing keys were invalid.")
    return payload


def _jwks(config) -> dict:
    supplied = config.get("GOOGLE_JWKS")
    if supplied is not None:
        return supplied
    endpoint = config.get("GOOGLE_JWKS_ENDPOINT") or DEFAULT_JWKS_ENDPOINT
    now = time.monotonic()
    cached = _JWKS_CACHE.get(endpoint)
    if cached and cached[0] > now:
        return cached[1]
    payload = _get_json(config, endpoint)
    _JWKS_CACHE[endpoint] = (now + 300, payload)
    return payload


def verify_id_token(config, token: str, expected_nonce: str, now: float | None = None) -> dict:
    if not token or token.count(".") != 2:
        raise OAuthError("id_token_malformed", "Google returned an invalid identity token.")
    try:
        header_b64, payload_b64, signature_b64 = token.split(".")
        header = _json_part(header_b64)
        claims = _json_part(payload_b64)
        signature = _b64url_decode(signature_b64)
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise OAuthError("id_token_malformed", "Google returned an invalid identity token.") from exc

    if header.get("alg") != "RS256":
        raise OAuthError("id_token_alg", "Google used an unsupported signing algorithm.")
    kid = header.get("kid")
    if not isinstance(kid, str) or not kid:
        raise OAuthError("id_token_kid", "Google's signing key identifier is missing.")

    keys = _jwks(config).get("keys")
    if not isinstance(keys, list):
        raise OAuthError("jwks_invalid", "Google's signing keys were invalid.")
    key = next(
        (item for item in keys if isinstance(item, dict) and item.get("kid") == kid),
        None,
    )
    if key is None:
        raise OAuthError("id_token_key", "Google's signing key could not be found.")
    if key.get("kty") != "RSA" or key.get("alg") not in (None, "RS256"):
        raise OAuthError("id_token_key", "Google's signing key type was unexpected.")

    signed = f"{header_b64}.{payload_b64}".encode("ascii")
    _verify_rs256(key, signed, signature)

    current = time.time() if now is None else now
    leeway = 60
    client_id = config["GOOGLE_CLIENT_ID"]
    issuers = config.get("GOOGLE_ISSUERS") or ("https://accounts.google.com",)
    if claims.get("iss") not in issuers:
        raise OAuthError("id_token_issuer", "Google's identity token issuer did not match.")
    audience = claims.get("aud")
    audiences = audience if isinstance(audience, list) else [audience]
    if client_id not in audiences:
        raise OAuthError("id_token_audience", "Google's identity token was issued for another app.")
    try:
        expires = float(claims["exp"])
        issued = float(claims["iat"])
    except (KeyError, TypeError, ValueError) as exc:
        raise OAuthError("id_token_claims", "Google's identity token is missing timestamps.") from exc
    if expires < current - leeway:
        raise OAuthError("id_token_expired", "Google's identity token has expired.")
    if issued > current + 300:
        raise OAuthError("id_token_issued", "Google's identity token time is invalid.")
    nonce = claims.get("nonce")
    if not isinstance(nonce, str) or not hmac.compare_digest(nonce, expected_nonce):
        raise OAuthError("id_token_nonce", "Google's identity token nonce did not match.")
    if not claims.get("sub"):
        raise OAuthError("id_token_subject", "Google's identity token has no account id.")
    if not claims.get("email") or not _valid_email(claims["email"]):
        raise OAuthError("id_token_email", "Google did not return a valid email address.")
    verified = claims.get("email_verified")
    if not (verified is True or str(verified).lower() == "true"):
        raise OAuthError(
            "email_unverified", "Your Google email address is not verified."
        )
    return claims


def _valid_email(value: str) -> bool:
    return isinstance(value, str) and "@" in value and len(value) <= 254


def _json_part(part: str) -> dict:
    raw = _b64url_decode(part)
    value = json.loads(raw.decode("utf-8"))
    if not isinstance(value, dict):
        raise ValueError("not an object")
    return value


def _b64url_decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode((value + padding).encode("ascii"))


def _verify_rs256(key: dict, message: bytes, signature: bytes) -> None:
    try:
        modulus = int.from_bytes(_b64url_decode(key["n"]), "big")
        exponent = int.from_bytes(_b64url_decode(key["e"]), "big")
    except (KeyError, ValueError, TypeError) as exc:
        raise OAuthError("id_token_key", "Google's signing key could not be parsed.") from exc
    if modulus.bit_length() < 2048 or exponent < 3 or exponent % 2 == 0:
        raise OAuthError("id_token_key", "Google's signing key is too weak.")
    if len(signature) * 8 != modulus.bit_length():
        raise OAuthError("id_token_signature", "Google's identity token signature was invalid.")

    digest_info = bytes.fromhex("3031300d060960864801650304020105000420")
    digest = hashlib.sha256(message).digest()
    t_len = len(digest_info) + len(digest)
    if modulus.bit_length() < 8 * (t_len + 11):
        raise OAuthError("id_token_key", "Google's signing key is too small.")
    encoded = b"\x00\x01" + b"\xff" * (modulus.bit_length() // 8 - t_len - 3) + b"\x00"
    encoded += digest_info + digest

    signature_int = int.from_bytes(signature, "big")
    if signature_int >= modulus:
        raise OAuthError("id_token_signature", "Google's identity token signature was invalid.")
    recovered = pow(signature_int, exponent, modulus).to_bytes(
        modulus.bit_length() // 8, "big"
    )
    if not hmac.compare_digest(recovered, encoded):
        raise OAuthError("id_token_signature", "Google's identity token signature was invalid.")
