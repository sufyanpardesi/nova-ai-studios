"""Content modules.

Phase 1 exposed "coming soon" pages for most modules. Phase 3 implements the
My Channels manager (YouTube read-only connection) while keeping other modules
honest and inactive.
"""

from __future__ import annotations

from flask import Blueprint, current_app, flash, redirect, render_template, request, url_for
from flask import g

from .. import auth, db, google_oauth, services, youtube
from ..navigation import MODULES
from ..security import client_ip, ip_hash, limiter

bp = Blueprint("modules", __name__, url_prefix="/app")


def _module_page(slug: str):
    module = MODULES[slug]
    return render_template(
        "module_soon.html",
        module=module,
        google=google_oauth.status(current_app.config),
    )


@bp.get("/channels")
@auth.login_required
def channels():
    rows = youtube.list_user_channels(g.user["id"])
    channels_view = []
    for row in rows:
        item = dict(row)
        item["channel_url"] = f"https://www.youtube.com/channel/{row['external_id']}"
        item["needs_reconnect"] = row["status"] != "connected"
        channels_view.append(item)
    return render_template(
        "channels.html",
        module=MODULES["channels"],
        google=google_oauth.status(current_app.config),
        youtube_status=youtube.status(current_app.config),
        channels=channels_view,
    )


@bp.post("/channels/youtube/connect")
@auth.login_required
def youtube_connect():
    limiter().hit("oauth", f"ip:{client_ip()}")
    limiter().hit("oauth", f"user:{g.user['id']}")
    st = youtube.status(current_app.config)
    if not st.enabled:
        db.audit(g.user["id"], "youtube.connect_blocked", "YouTube connect attempted while disabled.", ip_hash())
        flash(st.reason, "error")
        return redirect(url_for("modules.channels"))

    state, verifier = youtube.create_connect_state(
        g.user["id"], current_app.config["YOUTUBE_CONNECT_STATE_TTL_SECONDS"]
    )
    url = youtube.build_authorization_url(current_app.config, state, verifier)
    if not url:
        flash("YouTube connection is not available.", "error")
        return redirect(url_for("modules.channels"))
    db.audit(g.user["id"], "youtube.connect_started", "YouTube OAuth redirect started (read-only).", ip_hash())
    return redirect(url)


@bp.get("/channels/youtube/callback")
@auth.login_required
def youtube_callback():
    st = youtube.status(current_app.config)
    if not st.enabled:
        flash(st.reason, "error")
        return redirect(url_for("modules.channels"))

    error = request.args.get("error", "")
    if error:
        db.audit(g.user["id"], "youtube.connect_denied", "User denied/cancelled YouTube OAuth.", ip_hash())
        flash("YouTube connection was cancelled. No channel was connected.", "info")
        return redirect(url_for("modules.channels"))

    state_value = request.args.get("state", "")
    state_row = youtube.consume_connect_state(state_value, g.user["id"])
    if state_row is None:
        db.audit(g.user["id"], "youtube.state_rejected", "Invalid/expired/replayed YouTube OAuth state.", ip_hash())
        flash("The YouTube connection link was invalid or expired. Please try again.", "error")
        return redirect(url_for("modules.channels"))

    code = request.args.get("code", "")
    try:
        token_payload = youtube.exchange_code(current_app.config, code, state_row["code_verifier"])
        connection_id = youtube.create_connection_record(g.user["id"])
        # Store tokens before API call; refresh token required.
        youtube.store_connection_tokens(current_app.config, connection_id, g.user["id"], token_payload)
        access_token = str(token_payload.get("access_token") or "")
        channels_found = youtube.fetch_my_channels(current_app.config, access_token)
    except youtube.YouTubeError as exc:
        db.audit(g.user["id"], "youtube.connect_failed", f"code={exc.code}", ip_hash())
        flash(exc.message, "error")
        return redirect(url_for("modules.channels"))
    except Exception:
        current_app.logger.exception("youtube callback failed")
        db.audit(g.user["id"], "youtube.connect_failed", "code=unexpected", ip_hash())
        flash("YouTube connection could not be completed. Please try again.", "error")
        return redirect(url_for("modules.channels"))

    if not channels_found:
        # No channel accessible: do not keep dangling token connection.
        try:
            youtube.revoke_token_best_effort(current_app.config, token_payload.get("refresh_token") or token_payload.get("access_token"))
        except Exception:
            pass
        db.execute(
            "DELETE FROM oauth_connections WHERE id = ? AND user_id = ? AND provider = 'youtube'",
            (connection_id, g.user["id"]),
        )
        db.audit(g.user["id"], "youtube.no_channel", "OAuth succeeded but no YouTube channel was accessible.", ip_hash())
        flash(
            "Google authorization succeeded, but no YouTube channel was found for this Google account. "
            "A Google account is not the same as a YouTube channel. Create/select a YouTube channel in YouTube, then connect again.",
            "warning",
        )
        return redirect(url_for("modules.channels"))

    saved_ids = youtube.upsert_channels(g.user["id"], connection_id, channels_found)
    # If connection row ended up unused (shouldn't happen), clean it up.
    remaining = db.query_one(
        "SELECT COUNT(*) AS c FROM channels WHERE user_id = ? AND oauth_connection_id = ?",
        (g.user["id"], connection_id),
    )
    if remaining and remaining["c"] == 0:
        db.execute(
            "DELETE FROM oauth_connections WHERE id = ? AND user_id = ? AND provider = 'youtube'",
            (connection_id, g.user["id"]),
        )

    db.audit(g.user["id"], "youtube.connected", f"Connected {len(saved_ids)} channel(s).", ip_hash())
    flash(f"Connected {len(saved_ids)} YouTube channel(s). Read-only access only; no YouTube changes were made.", "success")
    return redirect(url_for("modules.channels"))


@bp.post("/channels/<channel_id>/disconnect")
@auth.login_required
def youtube_disconnect(channel_id: str):
    limiter().hit("oauth", f"ip:{client_ip()}")
    limiter().hit("oauth", f"user:{g.user['id']}")
    row = youtube.get_user_channel(g.user["id"], channel_id)
    if row is None:
        flash("Channel not found.", "error")
        return redirect(url_for("modules.channels"))
    try:
        ok = youtube.disconnect_channel(current_app.config, g.user["id"], channel_id)
    except Exception:
        current_app.logger.exception("youtube disconnect failed")
        db.audit(g.user["id"], "youtube.disconnect_failed", "Disconnect failed.", ip_hash())
        flash("Could not disconnect the channel. Please try again.", "error")
        return redirect(url_for("modules.channels"))
    if not ok:
        flash("Channel not found.", "error")
        return redirect(url_for("modules.channels"))
    db.audit(g.user["id"], "youtube.disconnected", f"Disconnected channel id={channel_id[:12]}.", ip_hash())
    flash("Channel disconnected. Stored authorization was removed. You can reconnect anytime.", "success")
    return redirect(url_for("modules.channels"))


@bp.post("/channels/<channel_id>/sync")
@auth.login_required
def youtube_sync(channel_id: str):
    limiter().hit("oauth", f"ip:{client_ip()}")
    limiter().hit("oauth", f"user:{g.user['id']}")
    row = youtube.get_user_channel(g.user["id"], channel_id)
    if row is None:
        flash("Channel not found.", "error")
        return redirect(url_for("modules.channels"))
    st = youtube.status(current_app.config)
    if not st.enabled:
        flash(st.reason, "error")
        return redirect(url_for("modules.channels"))
    try:
        youtube.sync_channel(current_app.config, g.user["id"], channel_id)
    except youtube.YouTubeError as exc:
        db.audit(g.user["id"], "youtube.sync_failed", f"code={exc.code}", ip_hash())
        flash(exc.message, "error")
        return redirect(url_for("modules.channels"))
    except Exception:
        current_app.logger.exception("youtube sync failed")
        flash("Could not refresh channel info. Please try again.", "error")
        return redirect(url_for("modules.channels"))
    db.audit(g.user["id"], "youtube.synced", "Channel info refreshed.", ip_hash())
    flash("Channel information refreshed from YouTube.", "success")
    return redirect(url_for("modules.channels"))


@bp.get("/trends")
@auth.login_required
def trends():
    return _module_page("trends")


@bp.get("/calendar")
@auth.login_required
def calendar():
    return _module_page("calendar")


@bp.get("/generator")
@auth.login_required
def generator():
    return _module_page("generator")


@bp.get("/library")
@auth.login_required
def library():
    return _module_page("library")


@bp.get("/review")
@auth.login_required
def review():
    return _module_page("review")


@bp.get("/uploads")
@auth.login_required
def uploads():
    return _module_page("uploads")


@bp.get("/history")
@auth.login_required
def history():
    return _module_page("history")


@bp.get("/analytics")
@auth.login_required
def analytics():
    return _module_page("analytics")


@bp.get("/studios")
@auth.login_required
def studios():
    return render_template(
        "studios.html",
        studios=services.studio_catalog(),
        google=google_oauth.status(current_app.config),
    )
