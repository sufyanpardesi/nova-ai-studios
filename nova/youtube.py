"""YouTube channel connection (Phase 3) — official OAuth + Data API, read-only.

This module is separate from Google sign-in. It requests only the YouTube
read-only scope, stores tokens encrypted at rest, and never performs write
operations on YouTube.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from . import db, token_crypto
from .config import APP_VERSION

USER_AGENT = f"NOVA-AI-Studios/{APP_VERSION}"

YOUTUBE_READONLY_SCOPE = "https://www.googleapis.com/auth/youtube.readonly"
MAX_RESPONSE_BYTES = 512 * 1024
DEFAULT_TIMEOUT = 15


class YouTubeError(Exception):
    def __init__(self, code: str, message: str, *, needs_reauth: bool = False):
        super().__init__(message)
        self.code = code
        self.message = message
        self.needs_reauth = needs_reauth


@dataclass(frozen=True)
class YouTubeStatus:
    configured: bool
    enabled: bool
    key_ready: bool
    reason: str
    redirect_uri: str = ""


def status(config) -> YouTubeStatus:
    client_id = bool((config.get("YOUTUBE_CLIENT_ID") or "").strip())
    client_secret = bool((config.get("YOUTUBE_CLIENT_SECRET") or "").strip())
    redirect_uri = (config.get("YOUTUBE_REDIRECT_URI") or "").strip()
    configured = client_id and client_secret and bool(redirect_uri)
    flag = bool(config.get("YOUTUBE_OAUTH_ENABLED"))
    key = token_crypto.load_key(config.get("TOKEN_ENCRYPTION_KEY"))
    key_ready = key is not None

    # Always return a status so the UI can show Connect button even when unconfigured.
    if configured and key_ready and flag:
        reason = (
            "YouTube connection is configured. Real owner browser OAuth is still required "
            "before claiming a live YouTube connection works."
        )
    elif flag and configured and not key_ready:
        reason = (
            "YouTube OAuth was requested, but NOVA_TOKEN_ENCRYPTION_KEY is missing or invalid. "
            "Secure token storage is disabled until a 32-byte key is configured."
        )
    elif flag and not configured:
        reason = (
            "YouTube OAuth was requested but client credentials or redirect URI are missing. "
            "The flow stays disabled — Connect button is shown so owner can configure."
        )
    elif configured and key_ready:
        reason = (
            "YouTube credentials and encryption key are present, but YouTube connect is disabled. "
            "Set NOVA_YOUTUBE_OAUTH_ENABLED=1 only after owner setup is complete."
        )
    elif configured:
        reason = (
            "YouTube credentials are present, but token encryption key is missing and connect is disabled."
        )
    else:
        reason = "YouTube connection is not configured. No OAuth request is sent to Google."
        # Show Connect button so owner can enter credentials.
    return YouTubeStatus(
        configured=configured,
        enabled=bool(flag and configured and key_ready),
        key_ready=key_ready,
        reason=reason,
        redirect_uri=redirect_uri,
    )


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _now_iso() -> str:
    return _now().isoformat(timespec="seconds")


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def new_state() -> str:
    return secrets.token_urlsafe(32)


def new_code_verifier() -> str:
    return secrets.token_urlsafe(64)[:96]


def code_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def _post_form(config, url: str, data: dict) -> dict:
    injected = config.get("YOUTUBE_HTTP_POST")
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
            "User-Agent": USER_AGENT,
        },
    )
    return _read_json_request(request)


def _get_json(config, url: str, *, headers: dict | None = None) -> dict:
    injected = config.get("YOUTUBE_HTTP_GET")
    if injected is not None:
        return injected(url, headers or {})
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
            **(headers or {}),
        },
    )
    return _read_json_request(request)


def _read_json_request(request: urllib.request.Request) -> dict:
    try:
        with urllib.request.urlopen(request, timeout=DEFAULT_TIMEOUT) as response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
            status_code = getattr(response, "status", 200)
    except urllib.error.HTTPError as exc:
        raw = b""
        try:
            raw = exc.read(MAX_RESPONSE_BYTES + 1)
        except Exception:
            raw = b""
        payload = None
        if raw:
            try:
                payload = json.loads(raw.decode("utf-8"))
            except Exception:
                payload = None
        if isinstance(payload, dict):
            payload["_http_status"] = exc.code
            return payload
        return {"_http_status": exc.code, "error": "http_error"}
    except Exception as exc:
        raise YouTubeError("network_error", "Could not reach Google/YouTube. Please try again.") from exc
    if len(raw) > MAX_RESPONSE_BYTES:
        raise YouTubeError("response_too_large", "Google/YouTube returned an unexpectedly large response.")
    try:
        payload = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise YouTubeError("invalid_json", "Google/YouTube returned an unreadable response.") from exc
    if not isinstance(payload, dict):
        raise YouTubeError("invalid_response", "Google/YouTube returned an invalid response.")
    payload.setdefault("_http_status", status_code)
    return payload


def build_authorization_url(config, state: str, verifier: str) -> str | None:
    st = status(config)
    if not st.enabled:
        return None
    params = {
        "client_id": config["YOUTUBE_CLIENT_ID"],
        "redirect_uri": config["YOUTUBE_REDIRECT_URI"],
        "response_type": "code",
        "scope": " ".join(config.get("YOUTUBE_SCOPES") or (YOUTUBE_READONLY_SCOPE,)),
        "state": state,
        "code_challenge": code_challenge(verifier),
        "code_challenge_method": "S256",
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
    }
    endpoint = config.get("YOUTUBE_AUTH_ENDPOINT") or "https://accounts.google.com/o/oauth2/v2/auth"
    return f"{endpoint}?{urllib.parse.urlencode(params)}"


def create_connect_state(user_id: str, ttl_seconds: int) -> tuple[str, str]:
    state = new_state()
    verifier = new_code_verifier()
    now_dt = _now()
    now = now_dt.isoformat(timespec="seconds")
    expires = (now_dt + timedelta(seconds=int(ttl_seconds))).isoformat(timespec="seconds")
    db.execute(
        """INSERT INTO youtube_connect_states
           (id, user_id, state_hash, code_verifier, created_at, expires_at, used_at)
           VALUES (?, ?, ?, ?, ?, ?, NULL)""",
        ("ycs_" + uuid.uuid4().hex, user_id, _digest(state), verifier, now, expires),
    )
    return state, verifier


def consume_connect_state(state: str, user_id: str):
    if not state:
        return None
    now = _now_iso()
    conn = db.get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            """SELECT * FROM youtube_connect_states
               WHERE state_hash = ? AND user_id = ? AND used_at IS NULL AND expires_at > ?""",
            (_digest(state), user_id, now),
        ).fetchone()
        if row is not None:
            cursor = conn.execute(
                "UPDATE youtube_connect_states SET used_at = ? WHERE id = ? AND used_at IS NULL",
                (now, row["id"]),
            )
            if cursor.rowcount != 1:
                row = None
        conn.commit()
        return row
    except Exception:
        conn.rollback()
        raise


def exchange_code(config, code: str, verifier: str) -> dict:
    if not code:
        raise YouTubeError("missing_code", "Google did not return an authorization code.")
    data = {
        "code": code,
        "client_id": config["YOUTUBE_CLIENT_ID"],
        "client_secret": config["YOUTUBE_CLIENT_SECRET"],
        "redirect_uri": config["YOUTUBE_REDIRECT_URI"],
        "grant_type": "authorization_code",
        "code_verifier": verifier,
    }
    endpoint = config.get("YOUTUBE_TOKEN_ENDPOINT") or "https://oauth2.googleapis.com/token"
    payload = _post_form(config, endpoint, data)
    if payload.get("_http_status", 200) >= 400:
        err = str(payload.get("error") or "token_error")
        if err in {"invalid_grant", "redirect_uri_mismatch"}:
            raise YouTubeError(err, "Google rejected the YouTube authorization. Please try connecting again.")
        raise YouTubeError(err, "Google could not complete YouTube authorization. Please try again.")
    if not payload.get("access_token"):
        raise YouTubeError("token_missing", "Google returned an incomplete token response.")
    return payload


def refresh_access_token(config, refresh_token: str) -> dict:
    data = {
        "client_id": config["YOUTUBE_CLIENT_ID"],
        "client_secret": config["YOUTUBE_CLIENT_SECRET"],
        "refresh_token": refresh_token,
        "grant_type": "refresh_token",
    }
    endpoint = config.get("YOUTUBE_TOKEN_ENDPOINT") or "https://oauth2.googleapis.com/token"
    payload = _post_form(config, endpoint, data)
    if payload.get("_http_status", 200) >= 400:
        err = str(payload.get("error") or "refresh_error")
        if err == "invalid_grant":
            raise YouTubeError(
                "invalid_grant",
                "YouTube authorization expired or was revoked. Please reconnect this channel.",
                needs_reauth=True,
            )
        raise YouTubeError(err, "Could not refresh YouTube access. Please try again.", needs_reauth=False)
    if not payload.get("access_token"):
        raise YouTubeError("token_missing", "Google returned an incomplete refresh response.", needs_reauth=False)
    return payload


def _auth_headers(access_token: str) -> dict:
    return {"Authorization": f"Bearer {access_token}"}


def fetch_my_channels(config, access_token: str) -> list[dict]:
    base = (config.get("YOUTUBE_API_BASE") or "https://www.googleapis.com/youtube/v3").rstrip("/")
    params = {
        "part": "snippet",
        "mine": "true",
        "maxResults": "50",
    }
    url = f"{base}/channels?{urllib.parse.urlencode(params)}"
    payload = _get_json(config, url, headers=_auth_headers(access_token))
    status_code = payload.get("_http_status", 200)
    if status_code == 401:
        raise YouTubeError("unauthorized", "YouTube access token was not accepted.", needs_reauth=True)
    if status_code == 403:
        reason = ""
        try:
            reason = payload["error"]["errors"][0]["reason"]
        except Exception:
            reason = str(payload.get("error") or "forbidden")
        if reason in {"quotaExceeded", "dailyLimitExceeded", "rateLimitExceeded", "userRateLimitExceeded"}:
            raise YouTubeError("quota_exceeded", "YouTube API quota limit reached. No channel data was changed. Try again later.")
        raise YouTubeError("forbidden", "YouTube API access was denied for this request. Check API/scopes configuration.")
    if status_code >= 400:
        raise YouTubeError("api_error", "YouTube API request failed. Please try again.")
    items = payload.get("items")
    if items is None:
        return []
    if not isinstance(items, list):
        raise YouTubeError("invalid_response", "YouTube API returned an invalid channel list.")
    channels = []
    for item in items:
        if not isinstance(item, dict):
            continue
        cid = str(item.get("id") or "").strip()
        snippet = item.get("snippet") or {}
        if not cid or not isinstance(snippet, dict):
            continue
        title = str(snippet.get("title") or "").strip()[:120] or "Untitled channel"
        description = str(snippet.get("description") or "").strip()[:1000]
        custom_url = str(snippet.get("customUrl") or "").strip()[:120]
        thumbs = snippet.get("thumbnails") or {}
        thumb = ""
        if isinstance(thumbs, dict):
            for key in ("medium", "default", "high"):
                part = thumbs.get(key)
                if isinstance(part, dict) and part.get("url"):
                    thumb = str(part["url"])[:500]
                    break
        channels.append(
            {
                "channel_id": cid,
                "title": title,
                "description": description,
                "handle": custom_url,
                "thumbnail_url": thumb,
                "channel_url": f"https://www.youtube.com/channel/{urllib.parse.quote(cid, safe='')}",
            }
        )
    return channels


def _enc_key(config) -> bytes:
    key = token_crypto.load_key(config.get("TOKEN_ENCRYPTION_KEY"))
    if key is None:
        raise YouTubeError(
            "encryption_key_missing",
            "Token encryption key is not configured. Owner must set NOVA_TOKEN_ENCRYPTION_KEY before connecting YouTube.",
        )
    return key


def _encrypt_token(config, value: str | None, *, aad: str) -> str | None:
    if not value:
        return None
    return token_crypto.encrypt(value, _enc_key(config), aad=aad)


def _decrypt_token(config, value: str | None, *, aad: str) -> str | None:
    if not value:
        return None
    try:
        return token_crypto.decrypt(value, _enc_key(config), aad=aad)
    except token_crypto.TokenCryptoError as exc:
        raise YouTubeError("token_decrypt_failed", "Stored YouTube authorization could not be read. Please reconnect.", needs_reauth=True) from exc


def _aad(connection_id: str, user_id: str) -> str:
    return f"youtube:{user_id}:{connection_id}"


def store_connection_tokens(config, connection_id: str, user_id: str, token_payload: dict, *, existing_refresh: str | None = None) -> None:
    access_token = str(token_payload.get("access_token") or "")
    refresh_token = str(token_payload.get("refresh_token") or "") or existing_refresh
    if not access_token:
        raise YouTubeError("token_missing", "Google returned no access token.")
    if not refresh_token:
        raise YouTubeError(
            "refresh_token_missing",
            "Google did not return a refresh token. Please try again and approve consent so NOVA can keep the connection authorized.",
            needs_reauth=True,
        )
    expires_in = token_payload.get("expires_in")
    expires_at = None
    try:
        if expires_in is not None:
            expires_at = (_now() + timedelta(seconds=int(expires_in))).isoformat(timespec="seconds")
    except Exception:
        expires_at = None
    scopes = str(token_payload.get("scope") or " ".join(config.get("YOUTUBE_SCOPES") or (YOUTUBE_READONLY_SCOPE,)))
    aad = _aad(connection_id, user_id)
    enc_access = _encrypt_token(config, access_token, aad=aad)
    enc_refresh = _encrypt_token(config, refresh_token, aad=aad)
    now = _now_iso()
    db.execute(
        """UPDATE oauth_connections
           SET access_token_encrypted = ?, refresh_token_encrypted = ?, scopes = ?,
               expires_at = ?, updated_at = ?
           WHERE id = ? AND user_id = ? AND provider = 'youtube'""",
        (enc_access, enc_refresh, scopes[:500], expires_at, now, connection_id, user_id),
    )


def _get_connection(connection_id: str, user_id: str):
    return db.query_one(
        """SELECT * FROM oauth_connections
           WHERE id = ? AND user_id = ? AND provider = 'youtube'""",
        (connection_id, user_id),
    )


def get_valid_access_token(config, connection_id: str, user_id: str) -> str:
    row = _get_connection(connection_id, user_id)
    if row is None:
        raise YouTubeError("not_connected", "This YouTube connection was not found.", needs_reauth=True)
    aad = _aad(connection_id, user_id)
    refresh_token = _decrypt_token(config, row["refresh_token_encrypted"], aad=aad)
    access_token = _decrypt_token(config, row["access_token_encrypted"], aad=aad)
    expires = _parse_iso(row["expires_at"])
    # Refresh if missing/expired/near expiry.
    if access_token and expires and expires > _now() + timedelta(seconds=60):
        return access_token
    if not refresh_token:
        raise YouTubeError("refresh_token_missing", "No refresh token is stored. Please reconnect.", needs_reauth=True)
    payload = refresh_access_token(config, refresh_token)
    # Preserve existing refresh token if provider doesn't return a new one.
    if not payload.get("refresh_token"):
        payload["refresh_token"] = refresh_token
    store_connection_tokens(config, connection_id, user_id, payload, existing_refresh=refresh_token)
    new_access = str(payload.get("access_token") or "")
    if not new_access:
        raise YouTubeError("token_missing", "Google returned no access token after refresh.", needs_reauth=True)
    return new_access


def create_connection_record(user_id: str) -> str:
    now = _now_iso()
    conn_id = "yoc_" + uuid.uuid4().hex
    # provider_account_id must be unique globally for provider; use local unique id.
    provider_account_id = "yt-" + uuid.uuid4().hex
    db.execute(
        """INSERT INTO oauth_connections
           (id, user_id, provider, provider_account_id, email, display_name, avatar_url,
            access_token_encrypted, refresh_token_encrypted, scopes, expires_at, created_at, updated_at)
           VALUES (?, ?, 'youtube', ?, '', '', '', NULL, NULL, ?, NULL, ?, ?)""",
        (conn_id, user_id, provider_account_id, YOUTUBE_READONLY_SCOPE, now, now),
    )
    return conn_id


def upsert_channels(user_id: str, connection_id: str, channels: list[dict]) -> list[str]:
    now = _now_iso()
    saved_ids: list[str] = []
    conn = db.get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        for ch in channels:
            existing = conn.execute(
                """SELECT id FROM channels
                   WHERE user_id = ? AND platform = 'youtube' AND external_id = ?""",
                (user_id, ch["channel_id"]),
            ).fetchone()
            if existing:
                conn.execute(
                    """UPDATE channels
                       SET oauth_connection_id = ?, title = ?, handle = ?, description = ?,
                           thumbnail_url = ?, status = 'connected', last_synced_at = ?
                       WHERE id = ? AND user_id = ?""",
                    (
                        connection_id,
                        ch["title"],
                        ch.get("handle") or "",
                        ch.get("description") or "",
                        ch.get("thumbnail_url") or "",
                        now,
                        existing["id"],
                        user_id,
                    ),
                )
                saved_ids.append(existing["id"])
            else:
                cid = "ch_" + uuid.uuid4().hex
                conn.execute(
                    """INSERT INTO channels
                       (id, user_id, oauth_connection_id, platform, external_id, title, handle,
                        description, thumbnail_url, status, connected_at, last_synced_at)
                       VALUES (?, ?, ?, 'youtube', ?, ?, ?, ?, ?, 'connected', ?, ?)""",
                    (
                        cid,
                        user_id,
                        connection_id,
                        ch["channel_id"],
                        ch["title"],
                        ch.get("handle") or "",
                        ch.get("description") or "",
                        ch.get("thumbnail_url") or "",
                        now,
                        now,
                    ),
                )
                saved_ids.append(cid)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return saved_ids


def mark_channel_needs_reauth(user_id: str, channel_id: str) -> None:
    db.execute(
        """UPDATE channels SET status = 'error', last_synced_at = ?
           WHERE id = ? AND user_id = ?""",
        (_now_iso(), channel_id, user_id),
    )


def list_user_channels(user_id: str):
    return db.query_all(
        """SELECT c.id, c.user_id, c.oauth_connection_id, c.external_id, c.title, c.handle,
                  c.description, c.thumbnail_url, c.status, c.connected_at, c.last_synced_at,
                  o.expires_at AS token_expires_at, o.scopes
           FROM channels c
           LEFT JOIN oauth_connections o ON o.id = c.oauth_connection_id AND o.user_id = c.user_id
           WHERE c.user_id = ? AND c.platform = 'youtube'
           ORDER BY c.connected_at DESC, c.title ASC""",
        (user_id,),
    )


def get_user_channel(user_id: str, channel_id: str):
    return db.query_one(
        """SELECT c.*, o.expires_at AS token_expires_at, o.scopes, o.updated_at AS token_updated_at
           FROM channels c
           LEFT JOIN oauth_connections o ON o.id = c.oauth_connection_id AND o.user_id = c.user_id
           WHERE c.id = ? AND c.user_id = ? AND c.platform = 'youtube'""",
        (channel_id, user_id),
    )


def revoke_token_best_effort(config, token: str | None) -> bool:
    if not token:
        return False
    endpoint = config.get("YOUTUBE_REVOKE_ENDPOINT") or "https://oauth2.googleapis.com/revoke"
    data = {"token": token}
    try:
        payload = _post_form(config, endpoint, data)
    except Exception:
        return False
    status_code = payload.get("_http_status", 200)
    return status_code < 400


def disconnect_channel(config, user_id: str, channel_id: str) -> bool:
    row = get_user_channel(user_id, channel_id)
    if row is None:
        return False
    connection_id = row["oauth_connection_id"]
    # Best-effort revoke using refresh token (preferred) or access token.
    if connection_id:
        conn_row = _get_connection(connection_id, user_id)
        if conn_row is not None:
            aad = _aad(connection_id, user_id)
            refresh = None
            access = None
            try:
                refresh = _decrypt_token(config, conn_row["refresh_token_encrypted"], aad=aad)
            except Exception:
                refresh = None
            try:
                access = _decrypt_token(config, conn_row["access_token_encrypted"], aad=aad)
            except Exception:
                access = None
            revoke_token_best_effort(config, refresh or access)

    conn = db.get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        # Delete channel (ownership constrained).
        deleted = conn.execute(
            "DELETE FROM channels WHERE id = ? AND user_id = ? AND platform = 'youtube'",
            (channel_id, user_id),
        ).rowcount
        if deleted != 1:
            conn.rollback()
            return False
        # If no other channels reference this connection, remove it.
        if connection_id:
            remaining = conn.execute(
                "SELECT COUNT(*) AS c FROM channels WHERE user_id = ? AND oauth_connection_id = ?",
                (user_id, connection_id),
            ).fetchone()["c"]
            if remaining == 0:
                conn.execute(
                    "DELETE FROM oauth_connections WHERE id = ? AND user_id = ? AND provider = 'youtube'",
                    (connection_id, user_id),
                )
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise


def sync_channel(config, user_id: str, channel_id: str) -> dict:
    row = get_user_channel(user_id, channel_id)
    if row is None:
        raise YouTubeError("not_found", "Channel not found.")
    connection_id = row["oauth_connection_id"]
    if not connection_id:
        mark_channel_needs_reauth(user_id, channel_id)
        raise YouTubeError("not_connected", "This channel has no authorization. Please reconnect.", needs_reauth=True)
    try:
        access = get_valid_access_token(config, connection_id, user_id)
    except YouTubeError as exc:
        if exc.needs_reauth:
            mark_channel_needs_reauth(user_id, channel_id)
        raise
    # Fetch all mine channels and update matching one.
    channels = fetch_my_channels(config, access)
    match = next((c for c in channels if c["channel_id"] == row["external_id"]), None)
    if match is None:
        # Channel no longer accessible under this authorization.
        mark_channel_needs_reauth(user_id, channel_id)
        raise YouTubeError(
            "channel_not_accessible",
            "This YouTube channel is no longer accessible with the current authorization. Please reconnect.",
            needs_reauth=True,
        )
    upsert_channels(user_id, connection_id, [match])
    updated = get_user_channel(user_id, channel_id)
    return dict(updated) if updated else dict(row)


# ---------------------------------------------------------------------------
# Phase 3 completion: explicit channel selection
# ---------------------------------------------------------------------------

def _sanitize_candidate(item: dict) -> dict:
    """Keep only public metadata returned by the API; never store tokens here."""

    return {
        "channel_id": str(item.get("channel_id") or "")[:128],
        "title": str(item.get("title") or "")[:120],
        "handle": str(item.get("handle") or "")[:120],
        "description": str(item.get("description") or "")[:1000],
        "thumbnail_url": str(item.get("thumbnail_url") or "")[:500],
        "channel_url": str(item.get("channel_url") or "")[:500],
    }


def create_pending_selection(user_id: str, connection_id: str, candidates: list[dict], ttl_seconds: int) -> str:
    """Store the channels found after OAuth so the user can choose which to save."""

    clean = [_sanitize_candidate(item) for item in candidates]
    clean = [item for item in clean if item["channel_id"]]
    now_dt = _now()
    now = now_dt.isoformat(timespec="seconds")
    expires = (now_dt + timedelta(seconds=int(ttl_seconds))).isoformat(timespec="seconds")
    selection_id = "yps_" + uuid.uuid4().hex
    db.execute(
        """INSERT INTO youtube_pending_selections
           (id, user_id, connection_id, candidates_json, created_at, expires_at, used_at)
           VALUES (?, ?, ?, ?, ?, ?, NULL)""",
        (selection_id, user_id, connection_id, json.dumps(clean), now, expires),
    )
    return selection_id


def get_pending_selection(selection_id: str, user_id: str):
    """Return an unused, unexpired, user-owned pending selection."""

    if not selection_id:
        return None
    return db.query_one(
        """SELECT p.* FROM youtube_pending_selections p
           JOIN oauth_connections o
             ON o.id = p.connection_id AND o.user_id = p.user_id AND o.provider = 'youtube'
           WHERE p.id = ? AND p.user_id = ? AND p.used_at IS NULL AND p.expires_at > ?""",
        (selection_id, user_id, _now_iso()),
    )


def consume_pending_selection(selection_id: str, user_id: str):
    """Atomically claim a pending selection so it cannot be replayed."""

    conn = db.get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            """SELECT p.* FROM youtube_pending_selections p
               JOIN oauth_connections o
                 ON o.id = p.connection_id AND o.user_id = p.user_id AND o.provider = 'youtube'
               WHERE p.id = ? AND p.user_id = ? AND p.used_at IS NULL AND p.expires_at > ?""",
            (selection_id, user_id, _now_iso()),
        ).fetchone()
        if row is not None:
            cursor = conn.execute(
                "UPDATE youtube_pending_selections SET used_at = ? WHERE id = ? AND used_at IS NULL",
                (_now_iso(), row["id"]),
            )
            if cursor.rowcount != 1:
                row = None
        conn.commit()
        return row
    except Exception:
        conn.rollback()
        raise


def discard_pending_selection(connection_id: str, user_id: str) -> None:
    db.execute(
        "DELETE FROM youtube_pending_selections WHERE connection_id = ? AND user_id = ?",
        (connection_id, user_id),
    )


def discard_connection(config, user_id: str, connection_id: str) -> None:
    """Best-effort revoke and remove an unused YouTube connection.

    Used when the user cancels or selects no channels. Any saved channels remain
    untouched; the connection row is only removed when no channel references it.
    """
    conn_row = _get_connection(connection_id, user_id)
    if conn_row is None:
        discard_pending_selection(connection_id, user_id)
        return
    aad = _aad(connection_id, user_id)
    token = None
    try:
        token = _decrypt_token(config, conn_row["refresh_token_encrypted"], aad=aad)
    except Exception:
        token = None
    if not token:
        try:
            token = _decrypt_token(config, conn_row["access_token_encrypted"], aad=aad)
        except Exception:
            token = None
    revoke_token_best_effort(config, token)

    conn = db.get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        remaining = conn.execute(
            "SELECT COUNT(*) AS c FROM channels WHERE user_id = ? AND oauth_connection_id = ?",
            (user_id, connection_id),
        ).fetchone()["c"]
        if remaining == 0:
            conn.execute(
                "DELETE FROM oauth_connections WHERE id = ? AND user_id = ? AND provider = 'youtube'",
                (connection_id, user_id),
            )
        conn.execute(
            "DELETE FROM youtube_pending_selections WHERE connection_id = ? AND user_id = ?",
            (connection_id, user_id),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def selected_candidates(row, submitted_ids: list[str]) -> list[dict]:
    """Validate submitted channel ids strictly against the stored candidates."""

    try:
        candidates = json.loads(row["candidates_json"] or "[]")
    except Exception:
        return []
    if not isinstance(candidates, list):
        return []
    allowed = {str(value) for value in submitted_ids}
    chosen: list[dict] = []
    seen: set[str] = set()
    for item in candidates:
        if not isinstance(item, dict):
            continue
        cid = str(item.get("channel_id") or "")
        if cid in allowed and cid not in seen:
            seen.add(cid)
            chosen.append(_sanitize_candidate(item))
    return chosen

# ---------------------------------------------------------------------------
# Phase 5: channel intelligence (read-only, real API data only)
# ---------------------------------------------------------------------------


def fetch_channel_detail(config, access_token: str, channel_external_id: str) -> dict:
    """Fetch real channel snippet+statistics for one authorized channel."""

    base = (config.get("YOUTUBE_API_BASE") or "https://www.googleapis.com/youtube/v3").rstrip("/")
    params = {
        "part": "snippet,statistics",
        "id": channel_external_id,
        "maxResults": "1",
    }
    url = f"{base}/channels?{urllib.parse.urlencode(params)}"
    payload = _get_json(config, url, headers=_auth_headers(access_token))
    status_code = payload.get("_http_status", 200)
    if status_code == 401:
        raise YouTubeError("unauthorized", "YouTube access token was not accepted.", needs_reauth=True)
    if status_code == 403:
        reason = ""
        try:
            reason = payload["error"]["errors"][0]["reason"]
        except Exception:
            reason = str(payload.get("error") or "forbidden")
        if reason in {"quotaExceeded", "dailyLimitExceeded", "rateLimitExceeded", "userRateLimitExceeded"}:
            raise YouTubeError("quota_exceeded", "YouTube API quota limit reached. No data was changed. Try again later.")
        raise YouTubeError("forbidden", "YouTube API access was denied for this request. Check API/scopes configuration.")
    if status_code >= 400:
        raise YouTubeError("api_error", "YouTube API request failed. Please try again.")
    items = payload.get("items")
    if not isinstance(items, list) or not items:
        raise YouTubeError("channel_not_accessible", "This YouTube channel is not accessible with the current authorization.", needs_reauth=True)
    item = items[0] if isinstance(items[0], dict) else {}
    snippet = item.get("snippet") if isinstance(item.get("snippet"), dict) else {}
    stats = item.get("statistics") if isinstance(item.get("statistics"), dict) else {}
    thumbs = snippet.get("thumbnails") if isinstance(snippet.get("thumbnails"), dict) else {}
    thumb = ""
    for key in ("medium", "default", "high"):
        part = thumbs.get(key)
        if isinstance(part, dict) and part.get("url"):
            thumb = str(part["url"])[:500]
            break
    out = {
        "channel_id": str(item.get("id") or channel_external_id),
        "title": str(snippet.get("title") or "").strip()[:120],
        "description": str(snippet.get("description") or "").strip()[:1000],
        "handle": str(snippet.get("customUrl") or "").strip()[:120],
        "thumbnail_url": thumb,
        "statistics": {},
    }
    for key in ("viewCount", "subscriberCount", "videoCount", "hiddenSubscriberCount"):
        val = stats.get(key)
        if val is not None and val != "":
            out["statistics"][key] = str(val)
    return out


def fetch_recent_videos(config, access_token: str, channel_external_id: str, *, max_results: int = 10) -> list[dict]:
    """Fetch recent public video metadata for an authorized channel.

    Uses read-only YouTube Data API endpoints. Returns only fields present in
    API responses; missing stats are left empty (never fabricated).
    """

    base = (config.get("YOUTUBE_API_BASE") or "https://www.googleapis.com/youtube/v3").rstrip("/")
    max_results = max(1, min(int(max_results or 10), 25))
    params = {
        "part": "snippet",
        "channelId": channel_external_id,
        "type": "video",
        "order": "date",
        "maxResults": str(max_results),
    }
    url = f"{base}/search?{urllib.parse.urlencode(params)}"
    payload = _get_json(config, url, headers=_auth_headers(access_token))
    status_code = payload.get("_http_status", 200)
    if status_code == 401:
        raise YouTubeError("unauthorized", "YouTube access token was not accepted.", needs_reauth=True)
    if status_code == 403:
        reason = ""
        try:
            reason = payload["error"]["errors"][0]["reason"]
        except Exception:
            reason = str(payload.get("error") or "forbidden")
        if reason in {"quotaExceeded", "dailyLimitExceeded", "rateLimitExceeded", "userRateLimitExceeded"}:
            raise YouTubeError("quota_exceeded", "YouTube API quota limit reached. No data was changed. Try again later.")
        raise YouTubeError("forbidden", "YouTube API access was denied for this request. Check API/scopes configuration.")
    if status_code >= 400:
        raise YouTubeError("api_error", "YouTube API request failed. Please try again.")
    items = payload.get("items")
    if not isinstance(items, list):
        raise YouTubeError("invalid_response", "YouTube API returned an invalid video list.")
    videos: list[dict] = []
    video_ids: list[str] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        id_obj = item.get("id") if isinstance(item.get("id"), dict) else {}
        vid = str(id_obj.get("videoId") or "").strip()
        snippet = item.get("snippet") if isinstance(item.get("snippet"), dict) else {}
        if not vid:
            continue
        thumbs = snippet.get("thumbnails") if isinstance(snippet.get("thumbnails"), dict) else {}
        thumb = ""
        for key in ("medium", "default", "high"):
            part = thumbs.get(key)
            if isinstance(part, dict) and part.get("url"):
                thumb = str(part["url"])[:500]
                break
        videos.append({
            "video_id": vid,
            "title": str(snippet.get("title") or "").strip()[:200],
            "description": str(snippet.get("description") or "").strip()[:1000],
            "published_at": str(snippet.get("publishedAt") or "").strip()[:40],
            "thumbnail_url": thumb,
            "view_count": "",
            "like_count": "",
            "comment_count": "",
        })
        video_ids.append(vid)

    # Best-effort statistics enrichment via videos.list (read-only). If this fails
    # with quota/auth, propagate the error so caller can show honest state.
    if video_ids:
        params2 = {"part": "statistics", "id": ",".join(video_ids), "maxResults": str(len(video_ids))}
        url2 = f"{base}/videos?{urllib.parse.urlencode(params2)}"
        payload2 = _get_json(config, url2, headers=_auth_headers(access_token))
        status2 = payload2.get("_http_status", 200)
        if status2 == 401:
            raise YouTubeError("unauthorized", "YouTube access token was not accepted.", needs_reauth=True)
        if status2 == 403:
            reason = ""
            try:
                reason = payload2["error"]["errors"][0]["reason"]
            except Exception:
                reason = str(payload2.get("error") or "forbidden")
            if reason in {"quotaExceeded", "dailyLimitExceeded", "rateLimitExceeded", "userRateLimitExceeded"}:
                raise YouTubeError("quota_exceeded", "YouTube API quota limit reached. No data was changed. Try again later.")
            raise YouTubeError("forbidden", "YouTube API access was denied for this request. Check API/scopes configuration.")
        if status2 >= 400:
            raise YouTubeError("api_error", "YouTube API request failed. Please try again.")
        items2 = payload2.get("items")
        stats_by_id: dict[str, dict] = {}
        if isinstance(items2, list):
            for it in items2:
                if not isinstance(it, dict):
                    continue
                vid = str(it.get("id") or "").strip()
                st = it.get("statistics") if isinstance(it.get("statistics"), dict) else {}
                if vid:
                    stats_by_id[vid] = st
        for v in videos:
            st = stats_by_id.get(v["video_id"], {})
            for src, dst in (("viewCount", "view_count"), ("likeCount", "like_count"), ("commentCount", "comment_count")):
                val = st.get(src)
                if val is not None and val != "":
                    v[dst] = str(val)
    return videos
