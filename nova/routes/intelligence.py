"""Phase 5 channel intelligence routes.

Shows real, user-owned YouTube metadata/snapshots only. Refresh uses the
existing read-only YouTube OAuth/token architecture. No fake metrics.
"""

from __future__ import annotations

from flask import current_app, flash, g, redirect, render_template, request, url_for

from .. import auth, db, youtube
from .. import intelligence as intelligence_service
from ..security import client_ip, ip_hash, limiter
from .modules import bp


def _selected_channel_id(channels, requested: str | None) -> str | None:
    if not channels:
        return None
    ids = {row["id"] for row in channels}
    if requested and requested in ids:
        return requested
    return channels[0]["id"]


@bp.get("/intelligence")
@auth.login_required
def intelligence():
    channels = intelligence_service.list_channels_for_user(g.user["id"])
    selected_id = _selected_channel_id(channels, request.args.get("channel"))
    selected = None
    snapshots = []
    videos = []
    metrics = None
    if selected_id:
        selected = intelligence_service.get_user_channel(g.user["id"], selected_id)
        snapshots = intelligence_service.list_snapshots(g.user["id"], selected_id)
        videos = intelligence_service.list_channel_videos(g.user["id"], selected_id)
        metrics = intelligence_service.available_metrics_summary(g.user["id"], selected_id)
    return render_template(
        "intelligence.html",
        module=_module_meta(),
        google_status=_google_status(),
        youtube_status=youtube.status(current_app.config),
        channels=channels,
        selected=selected,
        snapshots=snapshots,
        videos=videos,
        metrics=metrics,
    )


@bp.post("/intelligence/refresh")
@auth.login_required
def intelligence_refresh():
    limiter().hit("project", f"ip:{client_ip()}")
    limiter().hit("project", f"user:{g.user['id']}")
    channel_id = request.form.get("channel_id", "")
    channel = intelligence_service.get_user_channel(g.user["id"], channel_id)
    if channel is None:
        flash("Channel not found.", "error")
        return redirect(url_for("modules.intelligence"))

    st = youtube.status(current_app.config)
    if not st.enabled:
        db.audit(g.user["id"], "intelligence.refresh_blocked", "YouTube not enabled/configured.", ip_hash())
        flash(st.reason, "error")
        return redirect(url_for("modules.intelligence", channel=channel_id))

    try:
        result = intelligence_service.refresh_channel_intelligence(current_app.config, g.user["id"], channel_id)
    except youtube.YouTubeError as exc:
        db.audit(g.user["id"], "intelligence.refresh_failed", f"code={exc.code}", ip_hash())
        flash(exc.message, "error")
        return redirect(url_for("modules.intelligence", channel=channel_id))
    except Exception:
        current_app.logger.exception("intelligence refresh failed")
        db.audit(g.user["id"], "intelligence.refresh_failed", "code=unexpected", ip_hash())
        flash("Could not refresh channel intelligence. Please try again.", "error")
        return redirect(url_for("modules.intelligence", channel=channel_id))

    db.audit(
        g.user["id"],
        "intelligence.refreshed",
        f"Saved snapshot {result['snapshot_id'][:12]}..., videos={result['videos_saved']}",
        ip_hash(),
    )
    flash(
        f"Channel intelligence refreshed. Snapshot saved ({result['videos_saved']} video record(s) updated).",
        "success",
    )
    return redirect(url_for("modules.intelligence", channel=channel_id))


def _module_meta() -> dict:
    return {
        "title": "Channel Intelligence",
        "eyebrow": "Real-data insights",
        "icon": "chart",
        "phase": 5,
        "summary": "See real metadata and saved snapshots for channels you authorized.",
    }


def _google_status():
    # local import to avoid circular surprises
    from .. import google_oauth
    return google_oauth.status(current_app.config)
