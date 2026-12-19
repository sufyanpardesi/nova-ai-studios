"""Phase 5 channel intelligence service layer.

Real-data only. This module reads channels the current user actually
authorised and stores snapshots/metadata returned by the YouTube read-only API.
It never invents views, subscribers or revenue, and never returns encrypted
tokens or any other credential material.
"""

from __future__ import annotations

import json
import uuid

from . import db, youtube

UNAVAILABLE_LABEL = "Unavailable — no authorised statistics collected"
SNAPSHOT_SOURCE = "youtube_data_api"

REAL_METRIC_KEYS = (
    "viewCount",
    "subscriberCount",
    "videoCount",
    "hiddenSubscriberCount",
)

METRIC_FIELDS = (
    ("viewCount", "Views"),
    ("subscriberCount", "Subscribers"),
    ("videoCount", "Videos"),
    ("hiddenSubscriberCount", "Subscribers hidden"),
)


def list_channels_for_user(user_id: str):
    """Return only channels owned by ``user_id``, using stored fields only."""

    return db.query_all(
        """SELECT id, user_id, oauth_connection_id, platform, external_id, title,
                  handle, description, thumbnail_url, status, connected_at, last_synced_at
           FROM channels
           WHERE user_id = ?
           ORDER BY connected_at DESC, title ASC""",
        (user_id,),
    )


def get_user_channel(user_id: str, channel_id: str):
    """Return one channel only when it belongs to ``user_id``; no token columns."""

    return db.query_one(
        """SELECT id, user_id, oauth_connection_id, platform, external_id, title,
                  handle, description, thumbnail_url, status, connected_at, last_synced_at
           FROM channels
           WHERE id = ? AND user_id = ? AND platform = 'youtube'""",
        (channel_id, user_id),
    )


def list_snapshots(user_id: str, channel_id: str | None = None):
    """List real snapshots for the user's channels, newest first."""

    sql = """SELECT s.*, c.title AS channel_title, c.external_id
             FROM channel_snapshots s
             JOIN channels c ON c.id = s.channel_id AND c.user_id = s.user_id
             WHERE s.user_id = ?"""
    params: list[str] = [user_id]
    if channel_id:
        sql += " AND s.channel_id = ?"
        params.append(channel_id)
    sql += " ORDER BY s.captured_at DESC, s.id DESC LIMIT 100"
    return db.query_all(sql, tuple(params))


def list_channel_videos(user_id: str, channel_id: str, *, limit: int = 25):
    """List saved authorized video metadata for a user-owned channel."""

    limit = max(1, min(int(limit or 25), 100))
    return db.query_all(
        """SELECT v.*
           FROM channel_videos v
           JOIN channels c ON c.id = v.channel_id AND c.user_id = v.user_id
           WHERE v.user_id = ? AND v.channel_id = ?
           ORDER BY COALESCE(NULLIF(v.published_at, ''), v.captured_at) DESC, v.captured_at DESC
           LIMIT ?""",
        (user_id, channel_id, limit),
    )


def _extract_real_metrics(payload) -> dict:
    """Keep only genuine statistics fields from an API response payload."""

    if not isinstance(payload, dict):
        return {}
    stats = payload.get("statistics")
    if not isinstance(stats, dict):
        stats = payload
    metrics: dict = {}
    for key in REAL_METRIC_KEYS:
        value = stats.get(key)
        if value is not None and value != "":
            metrics[key] = str(value)
    return metrics


def _save_channel_videos(user_id: str, channel_id: str, videos: list[dict], captured_at: str) -> int:
    conn = db.get_db()
    saved = 0
    try:
        conn.execute("BEGIN IMMEDIATE")
        for video in videos:
            vid = str(video.get("video_id") or "").strip()
            if not vid:
                continue
            row = conn.execute(
                "SELECT id FROM channel_videos WHERE user_id = ? AND channel_id = ? AND video_id = ?",
                (user_id, channel_id, vid),
            ).fetchone()
            if row:
                conn.execute(
                    """UPDATE channel_videos
                       SET title = ?, description = ?, published_at = ?, thumbnail_url = ?,
                           view_count = ?, like_count = ?, comment_count = ?, captured_at = ?, source = ?
                       WHERE id = ? AND user_id = ?""",
                    (
                        str(video.get("title") or "")[:200],
                        str(video.get("description") or "")[:1000],
                        str(video.get("published_at") or "")[:40],
                        str(video.get("thumbnail_url") or "")[:500],
                        str(video.get("view_count") or "")[:40],
                        str(video.get("like_count") or "")[:40],
                        str(video.get("comment_count") or "")[:40],
                        captured_at,
                        SNAPSHOT_SOURCE,
                        row["id"],
                        user_id,
                    ),
                )
            else:
                conn.execute(
                    """INSERT INTO channel_videos
                       (id, user_id, channel_id, video_id, title, description, published_at,
                        thumbnail_url, view_count, like_count, comment_count, captured_at, source)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        "vid_" + uuid.uuid4().hex,
                        user_id,
                        channel_id,
                        vid,
                        str(video.get("title") or "")[:200],
                        str(video.get("description") or "")[:1000],
                        str(video.get("published_at") or "")[:40],
                        str(video.get("thumbnail_url") or "")[:500],
                        str(video.get("view_count") or "")[:40],
                        str(video.get("like_count") or "")[:40],
                        str(video.get("comment_count") or "")[:40],
                        captured_at,
                        SNAPSHOT_SOURCE,
                    ),
                )
            saved += 1
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return saved


def refresh_channel_intelligence(config, user_id: str, channel_id: str, *, max_videos: int = 10) -> dict:
    """Refresh real channel metadata/stats and recent videos from YouTube.

    Requires owner-configured YouTube OAuth + stored encrypted tokens.
    No fake data is stored when API data is unavailable.
    """

    st = youtube.status(config)
    if not st.enabled:
        raise youtube.YouTubeError("youtube_disabled", st.reason)

    channel = get_user_channel(user_id, channel_id)
    if channel is None:
        raise youtube.YouTubeError("not_found", "Channel not found.")
    if str(channel["status"] or "") != "connected":
        raise youtube.YouTubeError(
            "not_connected",
            "This channel needs to be reconnected before intelligence data can be refreshed.",
            needs_reauth=True,
        )

    connection_id = youtube.get_user_channel(user_id, channel_id)["oauth_connection_id"] if youtube.get_user_channel(user_id, channel_id) else None
    # Re-fetch full row including oauth_connection_id via youtube module
    full = youtube.get_user_channel(user_id, channel_id)
    if full is None or not full["oauth_connection_id"]:
        youtube.mark_channel_needs_reauth(user_id, channel_id)
        raise youtube.YouTubeError("not_connected", "This channel has no authorization. Please reconnect.", needs_reauth=True)

    try:
        access = youtube.get_valid_access_token(config, full["oauth_connection_id"], user_id)
    except youtube.YouTubeError as exc:
        if exc.needs_reauth:
            youtube.mark_channel_needs_reauth(user_id, channel_id)
        raise

    detail = youtube.fetch_channel_detail(config, access, str(full["external_id"]))
    # Update stored channel metadata (real values only).
    db.execute(
        """UPDATE channels
           SET title = ?, handle = ?, description = ?, thumbnail_url = ?,
               status = 'connected', last_synced_at = ?
           WHERE id = ? AND user_id = ?""",
        (
            detail.get("title") or full["title"] or "",
            detail.get("handle") or "",
            detail.get("description") or "",
            detail.get("thumbnail_url") or "",
            db.utc_now(),
            channel_id,
            user_id,
        ),
    )

    videos = youtube.fetch_recent_videos(config, access, str(full["external_id"]), max_results=max_videos)
    captured_at = db.utc_now()
    metrics = _extract_real_metrics(detail)
    snapshot_id = "snap_" + uuid.uuid4().hex
    stored = get_user_channel(user_id, channel_id) or channel
    db.execute(
        """INSERT INTO channel_snapshots
           (id, user_id, channel_id, captured_at, title, description, thumbnail_url,
            metrics_json, source)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            snapshot_id,
            user_id,
            channel_id,
            captured_at,
            str(stored["title"] or ""),
            str(stored["description"] or ""),
            str(stored["thumbnail_url"] or ""),
            json.dumps(metrics, sort_keys=True) if metrics else "{}",
            SNAPSHOT_SOURCE,
        ),
    )
    videos_saved = _save_channel_videos(user_id, channel_id, videos, captured_at)
    return {
        "snapshot_id": snapshot_id,
        "captured_at": captured_at,
        "metrics": metrics,
        "videos_saved": videos_saved,
    }


def available_metrics_summary(user_id: str, channel_id: str | None = None) -> dict:
    """Describe which metrics are really available and label the rest honestly."""

    snapshots = list_snapshots(user_id, channel_id)
    latest = snapshots[0] if snapshots else None
    payload: dict = {}
    if latest is not None:
        try:
            parsed = json.loads(latest["metrics_json"] or "{}")
            if isinstance(parsed, dict):
                payload = parsed
        except (TypeError, ValueError):
            payload = {}

    items = []
    for key, label in METRIC_FIELDS:
        value = payload.get(key)
        available = value is not None and value != ""
        items.append(
            {
                "api_key": key,
                "label": label,
                "value": str(value) if available else UNAVAILABLE_LABEL,
                "available": bool(available),
            }
        )

    return {
        "channel_id": channel_id or "",
        "metrics": items,
        "unavailable_label": UNAVAILABLE_LABEL,
        "captured_at": latest["captured_at"] if latest is not None else None,
        "source": latest["source"] if latest is not None else "",
        "has_snapshots": bool(snapshots),
        "snapshot_count": len(snapshots),
    }
