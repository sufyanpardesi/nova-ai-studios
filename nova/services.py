"""Read models for the dashboard and the account data export."""

from __future__ import annotations

import json
from typing import Any

from . import db


def dashboard_summary(user_id: str) -> dict[str, Any]:
    counts = {
        "channels": db.query_one(
            "SELECT COUNT(*) AS c FROM channels WHERE user_id = ? AND status = 'connected'",
            (user_id,),
        )["c"],
        "videos": db.query_one(
            "SELECT COUNT(*) AS c FROM video_projects WHERE user_id = ?", (user_id,)
        )["c"],
        "in_production": db.query_one(
            "SELECT COUNT(*) AS c FROM video_projects WHERE user_id = ? AND status = 'in_production'",
            (user_id,),
        )["c"],
        "awaiting_review": db.query_one(
            "SELECT COUNT(*) AS c FROM video_projects WHERE user_id = ? AND status = 'awaiting_review'",
            (user_id,),
        )["c"],
    }
    activity = db.query_all(
        """SELECT event, detail, created_at FROM audit_log
           WHERE user_id = ? ORDER BY created_at DESC, id DESC LIMIT 6""",
        (user_id,),
    )
    queue = db.query_all(
        """SELECT r.status, r.created_at, v.title
           FROM render_jobs r
           JOIN video_projects v ON v.id = r.video_project_id AND v.user_id = r.user_id
           WHERE r.user_id = ? AND r.status IN ('queued', 'running')
           ORDER BY r.created_at ASC LIMIT 5""",
        (user_id,),
    )
    recent_videos = db.query_all(
        """SELECT id, title, format, status, created_at FROM video_projects
           WHERE user_id = ? ORDER BY created_at DESC LIMIT 4""",
        (user_id,),
    )
    channels = db.query_all(
        """SELECT id, title, handle, status, connected_at FROM channels
           WHERE user_id = ? ORDER BY connected_at ASC""",
        (user_id,),
    )
    return {
        "counts": counts,
        "activity": activity,
        "queue": queue,
        "recent_videos": recent_videos,
        "channels": channels,
    }


EXPORTABLE_TABLES = (
    "profiles",
    "user_settings",
    "oauth_connections",
    "channels",
    "channel_preferences",
    "content_strategies",
    "research_records",
    "scripts",
    "media_assets",
    "video_projects",
    "render_jobs",
    "approvals",
    "uploads",
    "schedules",
    "audit_log",
)


def export_account(user_id: str) -> dict[str, Any]:
    """Return the user's own data, never credentials or live session tokens."""

    user = db.query_one(
        """SELECT id, email, email_verified, email_verified_at, status,
                  password_auth_enabled, totp_enabled,
                  password_changed_at, created_at, updated_at
           FROM users WHERE id = ?""",
        (user_id,),
    )
    if user is None:
        raise LookupError("user not found")

    payload: dict[str, Any] = {
        "exported_at": db.utc_now(),
        "account": dict(user),
        "sessions": [],
        "data": {},
    }

    sessions = db.query_all(
        """SELECT id, created_at, last_seen_at, expires_at, revoked_at, user_agent
           FROM sessions WHERE user_id = ? ORDER BY created_at DESC""",
        (user_id,),
    )
    payload["sessions"] = [dict(row) for row in sessions]

    for table in EXPORTABLE_TABLES:
        columns = {
            row["name"]
            for row in db.query_all(f"PRAGMA table_info({table})")
        }
        if "user_id" not in columns:
            continue
        safe_columns = [
            col
            for col in columns
            if col
            not in {
                "access_token_encrypted",
                "refresh_token_encrypted",
                "token_hash",
                "csrf_token",
                "ip_hash",
                "totp_secret",
                "code_hash",
            }
        ]
        if not safe_columns:
            continue
        ordered = sorted(safe_columns)
        rows = db.query_all(
            f"SELECT {', '.join(ordered)} FROM {table} WHERE user_id = ?",
            (user_id,),
        )
        payload["data"][table] = [dict(row) for row in rows]

    return payload


def export_json(user_id: str) -> str:
    return json.dumps(export_account(user_id), indent=2, ensure_ascii=False)


def studio_catalog() -> list:
    return db.query_all(
        "SELECT * FROM studios ORDER BY sort_order ASC"
    )


def feature_status() -> list[dict[str, Any]]:
    """Honest phase status for the help page. Matches ROADMAP.md."""

    return [
        {"phase": 1, "name": "Foundation and dashboard", "state": "Delivered"},
        {"phase": 2, "name": "Authentication, email and account protection", "state": "Delivered (local). Live Google OAuth still needs owner config/verification"},
        {"phase": 3, "name": "YouTube channel manager", "state": "Implemented locally (read-only connect/select/list/disconnect/sync). Live YouTube OAuth/API unverified without owner credentials"},
        {"phase": 4, "name": "Content studios", "state": "Delivered locally (studio project workspaces, templates, source notes; no generation/upload automation)"},
        {"phase": 5, "name": "Channel intelligence", "state": "Delivered locally (saved metadata/snapshots/video list, refresh flow). Live YouTube API/OAuth unverified"},
        {"phase": 6, "name": "AI video production", "state": "Delivered locally as basic workflow (script/scene/subtitle + FFmpeg local render when available; no paid AI APIs)"},
        {"phase": 7, "name": "Trend research engine", "state": "Delivered locally (source-recorded research, search/filter/export; no fake trends; no live trend API)"},
        {"phase": 8, "name": "Library and upload manager", "state": "Delivered locally (library + review/approval + calendar + upload manager queue/history + analytics). No real YouTube publishing; external live integrations unverified"},
        {"phase": 9, "name": "Studio assistant", "state": "Delivered locally (rule-based, uses user workspace data, conversation history; no external AI provider)"},
    ]
