"""Content modules.

Phase 1 exposed "coming soon" pages for most modules. Phase 3 implements the
My Channels manager (YouTube read-only connection) while keeping other modules
honest and inactive.
"""

from __future__ import annotations

import json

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
    connection_id = None
    token_payload = None
    try:
        token_payload = youtube.exchange_code(current_app.config, code, state_row["code_verifier"])
        connection_id = youtube.create_connection_record(g.user["id"])
        # Store tokens before API call; refresh token required.
        youtube.store_connection_tokens(current_app.config, connection_id, g.user["id"], token_payload)
        access_token = str(token_payload.get("access_token") or "")
        channels_found = youtube.fetch_my_channels(current_app.config, access_token)
    except youtube.YouTubeError as exc:
        if connection_id:
            try:
                youtube.discard_connection(current_app.config, g.user["id"], connection_id)
            except Exception:
                current_app.logger.exception("youtube callback cleanup failed")
        db.audit(g.user["id"], "youtube.connect_failed", f"code={exc.code}", ip_hash())
        flash(exc.message, "error")
        return redirect(url_for("modules.channels"))
    except Exception:
        if connection_id:
            try:
                youtube.discard_connection(current_app.config, g.user["id"], connection_id)
            except Exception:
                current_app.logger.exception("youtube callback cleanup failed")
        current_app.logger.exception("youtube callback failed")
        db.audit(g.user["id"], "youtube.connect_failed", "code=unexpected", ip_hash())
        flash("YouTube connection could not be completed. Please try again.", "error")
        return redirect(url_for("modules.channels"))

    if not channels_found:
        # No channel accessible: do not keep dangling token connection.
        youtube.discard_connection(current_app.config, g.user["id"], connection_id)
        db.audit(g.user["id"], "youtube.no_channel", "OAuth succeeded but no YouTube channel was accessible.", ip_hash())
        flash(
            "Google authorization succeeded, but no YouTube channel was found for this Google account. "
            "A Google account is not the same as a YouTube channel. Create/select a YouTube channel in YouTube, then connect again.",
            "warning",
        )
        return redirect(url_for("modules.channels"))

    # Explicit selection: authorization alone does not save channels.
    selection_id = youtube.create_pending_selection(
        g.user["id"],
        connection_id,
        channels_found,
        current_app.config["YOUTUBE_SELECTION_TTL_SECONDS"],
    )
    db.audit(
        g.user["id"],
        "youtube.selection_pending",
        f"Found {len(channels_found)} channel(s); awaiting user selection.",
        ip_hash(),
    )
    return redirect(url_for("modules.youtube_select", selection_id=selection_id))


@bp.get("/channels/select")
@auth.login_required
def youtube_select(selection_id: str = ""):
    selection_id = request.args.get("selection_id", selection_id)
    row = youtube.get_pending_selection(selection_id, g.user["id"])
    if row is None:
        flash("That channel selection is invalid or has expired. Please connect again.", "error")
        return redirect(url_for("modules.channels"))
    try:
        candidates = json.loads(row["candidates_json"] or "[]")
    except Exception:
        candidates = []
    if not isinstance(candidates, list):
        candidates = []
    return render_template(
        "channels_select.html",
        module=MODULES["channels"],
        selection_id=row["id"],
        candidates=candidates,
        expires_at=row["expires_at"],
    )


@bp.post("/channels/select/confirm")
@auth.login_required
def youtube_select_confirm():
    limiter().hit("oauth", f"ip:{client_ip()}")
    limiter().hit("oauth", f"user:{g.user['id']}")
    selection_id = request.form.get("selection_id", "")
    row = youtube.consume_pending_selection(selection_id, g.user["id"])
    if row is None:
        db.audit(g.user["id"], "youtube.selection_rejected", "Invalid, expired or replayed selection.", ip_hash())
        flash("That channel selection is invalid or has expired. Please connect again.", "error")
        return redirect(url_for("modules.channels"))

    connection_id = row["connection_id"]
    submitted = request.form.getlist("channel_ids")
    chosen = youtube.selected_candidates(row, submitted)
    if not chosen:
        # No channel chosen: revoke best-effort and clean up unused authorization.
        youtube.discard_connection(current_app.config, g.user["id"], connection_id)
        db.audit(g.user["id"], "youtube.selection_empty", "User selected no channels; authorization discarded.", ip_hash())
        flash("No channels were saved. No authorization was kept.", "info")
        return redirect(url_for("modules.channels"))

    saved_ids = youtube.upsert_channels(g.user["id"], connection_id, chosen)
    youtube.discard_pending_selection(connection_id, g.user["id"])
    db.audit(g.user["id"], "youtube.connected", f"User selected {len(saved_ids)} channel(s).", ip_hash())
    flash(
        f"Saved {len(saved_ids)} selected YouTube channel(s). Access is read-only; NOVA never changes YouTube.",
        "success",
    )
    return redirect(url_for("modules.channels"))


@bp.post("/channels/select/cancel")
@auth.login_required
def youtube_select_cancel():
    limiter().hit("oauth", f"ip:{client_ip()}")
    limiter().hit("oauth", f"user:{g.user['id']}")
    selection_id = request.form.get("selection_id", "")
    row = youtube.consume_pending_selection(selection_id, g.user["id"])
    if row is None:
        db.audit(g.user["id"], "youtube.selection_rejected", "Invalid, expired or replayed cancel.", ip_hash())
        return redirect(url_for("modules.channels"))
    connection_id = row["connection_id"]
    youtube.discard_connection(current_app.config, g.user["id"], connection_id)
    db.audit(g.user["id"], "youtube.selection_cancelled", "User cancelled channel selection.", ip_hash())
    flash("YouTube connection was cancelled. No channel data was saved.", "info")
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


# Phase 4-9 routes are implemented in sibling route modules that attach to
# this same blueprint (studios, intelligence, production, research, library,
# assistant, review, calendar, uploads/history, analytics).
