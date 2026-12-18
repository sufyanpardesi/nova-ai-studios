"""Profile, security, privacy, 2FA, export and deletion routes."""

from __future__ import annotations

from datetime import datetime, timezone

from flask import (
    Blueprint,
    Response,
    abort,
    current_app,
    flash,
    g,
    make_response,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from .. import auth, db, emailer, google_oauth, services, totp
from ..security import client_ip, ip_hash, limiter, rotate_csrf

bp = Blueprint("settings", __name__, url_prefix="/app")


def _current_user():
    return auth.get_user(g.user["id"])


def _password_ok(user, supplied: str) -> bool:
    return bool(user["password_auth_enabled"]) and auth.verify_password(
        supplied, user["password_hash"]
    )


@bp.get("/settings")
@auth.login_required
def account():
    profile = db.query_one(
        "SELECT * FROM profiles WHERE user_id = ?", (g.user["id"],)
    )
    user = _current_user()
    return render_template(
        "settings.html",
        profile=profile,
        user=user,
        locales=auth.LOCALES,
        timezones=auth.TIMEZONES,
        google=google_oauth.status(current_app.config),
        google_connection=auth.google_connection_for_user(g.user["id"]),
        email_status=emailer.status(current_app.config),
    )


@bp.post("/settings")
@auth.login_required
def account_save():
    display_name = request.form.get("display_name", "")
    bio = request.form.get("bio", "").replace("\x00", "").strip()
    locale = request.form.get("locale", "en")
    timezone_name = request.form.get("timezone", "UTC")

    errors: list[str] = []
    name_error = auth.validate_display_name(display_name)
    if name_error:
        errors.append(name_error)
    if len(bio) > 300:
        errors.append("Bio must be 300 characters or fewer.")
    if locale not in auth.LOCALES:
        errors.append("Choose a supported interface language.")
    if timezone_name not in auth.TIMEZONES:
        errors.append("Choose a supported timezone.")

    if errors:
        for message in errors:
            flash(message, "error")
        return redirect(url_for("settings.account"))

    db.execute(
        """UPDATE profiles SET display_name = ?, bio = ?, locale = ?, timezone = ?, updated_at = ?
           WHERE user_id = ?""",
        (
            auth.clean_display_name(display_name),
            bio,
            locale,
            timezone_name,
            db.utc_now(),
            g.user["id"],
        ),
    )
    db.audit(g.user["id"], "profile.updated", "Profile settings updated.", ip_hash())
    flash("Profile settings saved.", "success")
    return redirect(url_for("settings.account"))


@bp.get("/security")
@auth.login_required
def security():
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    sessions = db.query_all(
        """SELECT id, created_at, last_seen_at, expires_at, revoked_at, auth_method,
                  ip_hash, user_agent
           FROM sessions WHERE user_id = ? ORDER BY revoked_at IS NULL DESC, created_at DESC
           LIMIT 20""",
        (g.user["id"],),
    )
    active_count = sum(
        1 for row in sessions if row["revoked_at"] is None and row["expires_at"] > now
    )
    events = db.query_all(
        """SELECT event, detail, created_at FROM audit_log
           WHERE user_id = ? ORDER BY created_at DESC, id DESC LIMIT 30""",
        (g.user["id"],),
    )
    user = _current_user()
    recovery_remaining = db.query_one(
        "SELECT COUNT(*) AS c FROM recovery_codes WHERE user_id = ? AND used_at IS NULL",
        (g.user["id"],),
    )["c"]
    return render_template(
        "security.html",
        sessions=sessions,
        active_count=active_count,
        events=events,
        user=user,
        google=google_oauth.status(current_app.config),
        google_connection=auth.google_connection_for_user(g.user["id"]),
        email_status=emailer.status(current_app.config),
        recovery_remaining=recovery_remaining,
        current_session_id=g.auth_session["id"] if g.auth_session else None,
    )


@bp.post("/security/password")
@auth.login_required
def change_password():
    limiter().hit("password", f"ip:{client_ip()}")
    current = request.form.get("current_password", "")
    new_password = request.form.get("new_password", "")
    confirm = request.form.get("confirm_password", "")

    user = _current_user()
    errors: list[str] = []
    if not user["password_auth_enabled"]:
        errors.append("This account signs in with Google. Set a password first.")
    elif not auth.verify_password(current, user["password_hash"]):
        errors.append("Current password is incorrect.")
    errors.extend(auth.password_errors(new_password, user["email"]))
    if new_password and auth.verify_password(new_password, user["password_hash"]):
        errors.append("Choose a password you have not used before.")
    if new_password != confirm:
        errors.append("The two new passwords do not match.")

    if errors:
        for message in errors:
            flash(message, "error")
        db.audit(
            g.user["id"], "password.change_failed", "Password change rejected.", ip_hash()
        )
        return redirect(url_for("settings.security"))

    now = db.utc_now()
    db.execute(
        "UPDATE users SET password_hash = ?, password_auth_enabled = 1, password_changed_at = ?, updated_at = ? WHERE id = ?",
        (auth.hash_password(new_password), now, now, g.user["id"]),
    )
    revoked = auth.revoke_other_sessions(g.user["id"], g.auth_session["id"])
    token = auth.rotate_session(
        g.user["id"],
        g.auth_session["id"],
        client_ip(),
        request.headers.get("User-Agent", ""),
        "password",
    )
    rotate_csrf()
    db.audit(
        g.user["id"],
        "password.changed",
        f"Password changed; {revoked} other session(s) revoked.",
        ip_hash(),
    )
    response = redirect(url_for("settings.security"))
    auth.set_auth_cookie(response, token)
    flash("Password changed. Other devices have been signed out.", "success")
    return response


@bp.post("/security/password/set")
@auth.login_required
def set_password():
    """Allow a verified Google-only account to add a local password."""
    limiter().hit("password", f"ip:{client_ip()}")
    user = _current_user()
    if user["password_auth_enabled"]:
        flash("A password is already set. Use Change password instead.", "info")
        return redirect(url_for("settings.security"))
    password = request.form.get("password", "")
    confirm = request.form.get("confirm_password", "")
    errors = auth.password_errors(password, user["email"])
    if password != confirm:
        errors.append("The two passwords do not match.")
    if errors:
        for message in errors:
            flash(message, "error")
        return redirect(url_for("settings.security"))
    auth.set_password(user["id"], password)
    token = auth.rotate_session(
        g.user["id"],
        g.auth_session["id"],
        client_ip(),
        request.headers.get("User-Agent", ""),
        "google",
    )
    rotate_csrf()
    db.audit(g.user["id"], "password.set", "Password added to a Google account.", ip_hash())
    response = redirect(url_for("settings.security"))
    auth.set_auth_cookie(response, token)
    flash("Password added. You can now sign in with email or Google.", "success")
    return response


@bp.get("/security/sessions")
@auth.login_required
def sessions_page():
    return redirect(url_for("settings.security"))


@bp.post("/security/sessions/<session_id>/revoke")
@auth.login_required
def revoke_session(session_id: str):
    if not auth.revoke_session(session_id, g.user["id"]):
        abort(404)
    db.audit(g.user["id"], "session.revoked", "A session was revoked.", ip_hash())
    if g.auth_session and g.auth_session["id"] == session_id:
        session.clear()
        response = redirect(url_for("auth.login"))
        auth.clear_auth_cookie(response)
        auth.clear_login_cookie(response)
        flash("That was your current session, so you have been signed out.", "success")
        return response
    flash("Session revoked.", "success")
    return redirect(url_for("settings.security"))


@bp.post("/security/sessions/revoke-others")
@auth.login_required
def revoke_others():
    revoked = auth.revoke_other_sessions(g.user["id"], g.auth_session["id"])
    db.audit(
        g.user["id"],
        "session.revoked_others",
        f"{revoked} other session(s) revoked.",
        ip_hash(),
    )
    flash(f"Other sessions revoked: {revoked}.", "success")
    return redirect(url_for("settings.security"))


# ---------------------------------------------------------------------------
# Two-factor authentication
# ---------------------------------------------------------------------------


@bp.get("/security/2fa/setup")
@auth.login_required
def two_factor_setup():
    user = _current_user()
    if user["totp_enabled"]:
        flash("Two-factor authentication is already enabled.", "info")
        return redirect(url_for("settings.security"))
    if not user["totp_secret"]:
        flash("Start the 2FA setup first.", "info")
        return redirect(url_for("settings.security"))
    return render_template(
        "security_2fa_setup.html",
        user=user,
        secret=totp.group_secret(user["totp_secret"]),
        provisioning_uri=totp.provisioning_uri(user["totp_secret"], user["email"]),
    )


@bp.post("/security/2fa/setup")
@auth.login_required
def two_factor_setup_start():
    limiter().hit("totp", f"ip:{client_ip()}")
    user = _current_user()
    if user["totp_enabled"]:
        flash("Two-factor authentication is already enabled.", "info")
        return redirect(url_for("settings.security"))
    if user["password_auth_enabled"] and not _password_ok(
        user, request.form.get("password", "")
    ):
        flash("Password is incorrect. 2FA setup was not started.", "error")
        return redirect(url_for("settings.security"))
    try:
        auth.begin_totp_setup(g.user["id"])
    except ValueError:
        flash("2FA setup could not be started. It may already be active.", "error")
        return redirect(url_for("settings.security"))
    db.audit(g.user["id"], "2fa.setup_started", "TOTP setup started.", ip_hash())
    flash("Scan or enter the secret, then confirm one code. The secret is shown once.", "info")
    return redirect(url_for("settings.two_factor_setup"))


@bp.post("/security/2fa/enable")
@auth.login_required
def two_factor_enable():
    limiter().hit("totp", f"ip:{client_ip()}")
    code = request.form.get("code", "")
    try:
        codes = auth.activate_totp(g.user["id"], code)
    except ValueError as exc:
        db.audit(g.user["id"], "2fa.enable_failed", "Invalid TOTP code during setup.", ip_hash())
        flash(str(exc), "error")
        return redirect(url_for("settings.two_factor_setup"))

    token = auth.rotate_session(
        g.user["id"],
        g.auth_session["id"],
        client_ip(),
        request.headers.get("User-Agent", ""),
        "password",
    )
    rotate_csrf()
    db.audit(g.user["id"], "2fa.enabled", "TOTP two-factor authentication enabled.", ip_hash())
    response = make_response(
        render_template(
            "security_2fa_codes.html",
            codes=codes,
            reason="Two-factor authentication is now enabled.",
        )
    )
    auth.set_auth_cookie(response, token)
    flash("2FA enabled. Save these recovery codes now; they are shown only once.", "success")
    return response


@bp.post("/security/2fa/disable")
@auth.login_required
def two_factor_disable():
    limiter().hit("totp", f"ip:{client_ip()}")
    user = _current_user()
    if not user["totp_enabled"]:
        flash("Two-factor authentication is not enabled.", "info")
        return redirect(url_for("settings.security"))
    if user["password_auth_enabled"] and not _password_ok(
        user, request.form.get("password", "")
    ):
        flash("Password is incorrect. 2FA remains enabled.", "error")
        return redirect(url_for("settings.security"))
    method = auth.verify_second_factor(
        g.user["id"], request.form.get("code", "")
    )
    if method is None:
        flash("A valid authenticator or recovery code is required. 2FA remains enabled.", "error")
        db.audit(g.user["id"], "2fa.disable_failed", "Invalid code during 2FA disable.", ip_hash())
        return redirect(url_for("settings.security"))
    auth.disable_totp(g.user["id"])
    token = auth.rotate_session(
        g.user["id"],
        g.auth_session["id"],
        client_ip(),
        request.headers.get("User-Agent", ""),
        "password",
    )
    rotate_csrf()
    db.audit(g.user["id"], "2fa.disabled", f"2FA disabled using {method}.", ip_hash())
    response = redirect(url_for("settings.security"))
    auth.set_auth_cookie(response, token)
    flash("Two-factor authentication disabled and recovery codes deleted.", "success")
    return response


@bp.post("/security/2fa/recovery-codes")
@auth.login_required
def two_factor_recovery_codes():
    limiter().hit("totp", f"ip:{client_ip()}")
    user = _current_user()
    if not user["totp_enabled"]:
        flash("Enable 2FA before generating recovery codes.", "info")
        return redirect(url_for("settings.security"))
    if user["password_auth_enabled"] and not _password_ok(
        user, request.form.get("password", "")
    ):
        flash("Password is incorrect. Recovery codes were not changed.", "error")
        return redirect(url_for("settings.security"))
    if auth.verify_second_factor(g.user["id"], request.form.get("code", "")) is None:
        flash("A valid authenticator code is required.", "error")
        return redirect(url_for("settings.security"))
    codes = auth.generate_recovery_codes(g.user["id"])
    db.audit(g.user["id"], "2fa.recovery_regenerated", "Recovery codes regenerated.", ip_hash())
    return render_template(
        "security_2fa_codes.html",
        codes=codes,
        reason="New recovery codes generated. Old codes no longer work.",
    )


@bp.post("/security/google/disconnect")
@auth.login_required
def google_disconnect():
    limiter().hit("password", f"ip:{client_ip()}")
    user = _current_user()
    connection = auth.google_connection_for_user(g.user["id"])
    if connection is None:
        flash("No Google account is linked.", "info")
        return redirect(url_for("settings.security"))
    if not user["password_auth_enabled"]:
        flash(
            "Set a password before disconnecting Google, otherwise you would lose access.",
            "error",
        )
        return redirect(url_for("settings.security"))
    if not _password_ok(user, request.form.get("password", "")):
        flash("Password is incorrect. Google remains linked.", "error")
        return redirect(url_for("settings.security"))
    auth.unlink_google_account(g.user["id"])
    token = auth.rotate_session(
        g.user["id"],
        g.auth_session["id"],
        client_ip(),
        request.headers.get("User-Agent", ""),
        "password",
    )
    rotate_csrf()
    db.audit(g.user["id"], "oauth.unlinked", "Google account disconnected.", ip_hash())
    response = redirect(url_for("settings.security"))
    auth.set_auth_cookie(response, token)
    flash("Google account disconnected. Email/password sign-in remains available.", "success")
    return response


@bp.post("/security/export")
@auth.login_required
def export_data():
    payload = services.export_json(g.user["id"])
    db.audit(g.user["id"], "data.exported", "Account data exported as JSON.", ip_hash())
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    response = Response(payload, mimetype="application/json")
    response.headers["Content-Disposition"] = (
        f'attachment; filename="nova-account-{stamp}.json"'
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@bp.post("/security/delete")
@auth.login_required
def delete_account():
    limiter().hit("delete", f"ip:{client_ip()}")
    password = request.form.get("password", "")
    confirmation = request.form.get("confirmation", "").strip()
    user = _current_user()

    if confirmation != "DELETE MY ACCOUNT":
        flash("Type DELETE MY ACCOUNT exactly to confirm deletion.", "error")
        return redirect(url_for("settings.security"))
    if user["password_auth_enabled"]:
        if not auth.verify_password(password, user["password_hash"]):
            flash("Password is incorrect. The account was not deleted.", "error")
            db.audit(
                g.user["id"],
                "account.delete_failed",
                "Deletion rejected: bad password.",
                ip_hash(),
            )
            return redirect(url_for("settings.security"))
    else:
        typed_email = auth.normalize_email(request.form.get("email_confirm", ""))
        if typed_email != auth.normalize_email(user["email"]):
            flash("Type your account email exactly to confirm deletion.", "error")
            db.audit(
                g.user["id"],
                "account.delete_failed",
                "Deletion rejected: email confirmation mismatch.",
                ip_hash(),
            )
            return redirect(url_for("settings.security"))

    user_id = g.user["id"]
    current_app.logger.warning("account deletion requested by user %s", user_id[:8])
    db.execute("DELETE FROM users WHERE id = ?", (user_id,))
    session.clear()
    response = redirect(url_for("public.landing"))
    auth.clear_auth_cookie(response)
    auth.clear_login_cookie(response)
    flash("Your account and its data have been deleted.", "success")
    return response


@bp.get("/help")
@auth.login_required
def help_page():
    return render_template(
        "help.html",
        features=services.feature_status(),
        google=google_oauth.status(current_app.config),
        email_status=emailer.status(current_app.config),
    )
