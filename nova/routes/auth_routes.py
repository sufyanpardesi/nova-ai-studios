"""Registration, sign-in, email verification, recovery, 2FA and Google OAuth."""

from __future__ import annotations

import hashlib

from flask import (
    Blueprint,
    current_app,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from .. import auth, db, emailer, google_oauth
from ..security import client_ip, ip_hash, limiter, rotate_csrf

bp = Blueprint("auth", __name__, url_prefix="/auth")


def _email_key(email: str) -> str:
    digest = hashlib.sha256(email.strip().lower().encode("utf-8")).hexdigest()[:20]
    return f"email:{digest}"


def _absolute(path: str) -> str:
    base = (current_app.config.get("PUBLIC_BASE_URL") or request.url_root).rstrip("/")
    return f"{base}{path}"


def _queue_verification(user, ip: str):
    if user["email_verified"]:
        return None
    token = auth.create_email_token(
        user["id"],
        auth.TOKEN_VERIFY_EMAIL,
        current_app.config["EMAIL_VERIFY_TTL_SECONDS"],
    )
    link = _absolute(url_for("auth.verify_email", token=token))
    name = ""
    try:
        name = (user["display_name"] or "").strip()
    except Exception:
        name = ""
    if not name:
        try:
            profile = db.query_one("SELECT display_name FROM profiles WHERE user_id = ?", (user["id"],))
            name = ((profile["display_name"] if profile else "") or "").strip()
        except Exception:
            name = ""
    name = name or "there"
    plain, html = emailer.build_action_email(
        title="Verify your email address",
        preheader="Confirm your NOVA AI Studios email address.",
        greeting=f"Hello {name},",
        intro=(
            "Please confirm this email address for your NOVA AI Studios account. "
            "This keeps account recovery and security notifications tied to the right person."
        ),
        action_label="Verify email address",
        action_url=link,
        expiry_text="This link expires in 24 hours and can be used only once.",
        security_note=(
            "If you did not create this account, ignore this email. "
            "NOVA AI Studios will never ask for your Gmail password or App Password."
        ),
        footer_note="If you requested a new link, older verification links may no longer work.",
    )
    result = emailer.send_email(
        current_app.config,
        user["email"],
        "Verify your NOVA AI Studios email",
        plain,
        html=html,
    )
    db.audit(
        user["id"],
        "email.verification_sent" if result.delivered else "email.verification_failed",
        f"Verification email backend={result.backend}; delivered={result.delivered}.",
        ip_hash(ip),
    )
    return result


def _queue_password_reset(user, ip: str):
    token = auth.create_email_token(
        user["id"],
        auth.TOKEN_RESET_PASSWORD,
        current_app.config["PASSWORD_RESET_TTL_SECONDS"],
    )
    link = _absolute(url_for("auth.reset_password", token=token))
    name = ""
    try:
        name = (user["display_name"] or "").strip()
    except Exception:
        name = ""
    if not name:
        try:
            profile = db.query_one("SELECT display_name FROM profiles WHERE user_id = ?", (user["id"],))
            name = ((profile["display_name"] if profile else "") or "").strip()
        except Exception:
            name = ""
    name = name or "there"
    plain, html = emailer.build_action_email(
        title="Reset your password",
        preheader="A password reset was requested for your NOVA AI Studios account.",
        greeting=f"Hello {name},",
        intro=(
            "We received a request to reset your NOVA AI Studios password. "
            "Use the secure button below to choose a new password."
        ),
        action_label="Reset password",
        action_url=link,
        expiry_text="This link expires in 30 minutes and can be used only once.",
        security_note=(
            "If you did not request this, ignore this email. Your password will stay unchanged. "
            "NOVA AI Studios will never ask for your Gmail password or App Password."
        ),
        footer_note="After a successful reset, all existing sessions are signed out for safety.",
    )
    result = emailer.send_email(
        current_app.config,
        user["email"],
        "Reset your NOVA AI Studios password",
        plain,
        html=html,
    )
    db.audit(
        user["id"],
        "password.reset_requested" if result.delivered else "email.reset_failed",
        f"Password reset email backend={result.backend}; delivered={result.delivered}.",
        ip_hash(ip),
    )
    return result


def _begin_second_factor(user, next_target: str, detail: str):
    """Create a pending login challenge instead of an authenticated session."""
    token = auth.create_login_challenge(
        user["id"], client_ip(), request.headers.get("User-Agent", "")
    )
    session.clear()
    rotate_csrf()
    session["post_2fa_next"] = auth.safe_next(next_target)
    db.audit(user["id"], "login.challenge_required", detail, ip_hash())
    response = redirect(url_for("auth.two_factor"))
    auth.set_login_cookie(response, token)
    flash("Enter your authenticator code to finish signing in.", "info")
    return response


def _complete_login(
    user,
    next_target: str,
    detail: str,
    recovery_used: bool = False,
    auth_method: str = "password",
):
    token, _session_id = auth.create_session(
        user["id"], client_ip(), request.headers.get("User-Agent", ""), auth_method
    )
    db.audit(user["id"], "login.success", detail, ip_hash())
    if recovery_used:
        db.audit(user["id"], "2fa.recovery_used", "A recovery code was used to sign in.", ip_hash())
    session.clear()
    rotate_csrf()
    response = redirect(auth.safe_next(next_target))
    auth.set_auth_cookie(response, token)
    auth.clear_login_cookie(response)
    flash("Signed in securely.", "success")
    return response


@bp.route("/register", methods=["GET", "POST"])
@auth.guest_only
def register():
    errors: list[str] = []
    values = {"email": "", "display_name": ""}

    if request.method == "POST":
        limiter().hit("register", f"ip:{client_ip()}")
        values["email"] = request.form.get("email", "").strip()
        values["display_name"] = request.form.get("display_name", "").strip()
        email = auth.normalize_email(values["email"])
        password = request.form.get("password", "")
        confirm = request.form.get("confirm_password", "")
        accepted = request.form.get("accept_terms") == "yes"

        if not auth.valid_email(email):
            errors.append("Enter a valid email address.")
        name_error = auth.validate_display_name(values["display_name"])
        if name_error:
            errors.append(name_error)
        errors.extend(auth.password_errors(password, email))
        if password != confirm:
            errors.append("The two passwords do not match.")
        if not accepted:
            errors.append("Please confirm that you accept the acceptable-use and privacy terms.")

        if not errors:
            if auth.get_user_by_email(email) is not None:
                errors.append("An account with this email already exists. Try signing in instead.")
            else:
                try:
                    user_id = auth.create_user(
                        email, password, values["display_name"], client_ip()
                    )
                except Exception:
                    current_app.logger.exception("registration failed")
                    errors.append("We could not create the account. Please try again.")
                else:
                    db.audit(
                        user_id,
                        "account.signup_completed",
                        "Email/password account created.",
                        ip_hash(),
                    )
                    user = auth.get_user(user_id)
                    delivery = _queue_verification(user, client_ip())
                    token, _session_id = auth.create_session(
                        user_id, client_ip(), request.headers.get("User-Agent", "")
                    )
                    session.clear()
                    rotate_csrf()
                    response = redirect(url_for("dashboard.overview"))
                    auth.set_auth_cookie(response, token)
                    if delivery is not None and delivery.delivered:
                        if delivery.backend == "outbox":
                            flash(
                                "Account created. A verification link was written to the local outbox (no email left this device).",
                                "success",
                            )
                        else:
                            flash(
                                "Account created. A verification email was sent to your registered email address.",
                                "success",
                            )
                    elif delivery is not None:
                        flash(
                            "Account created, but the verification email could not be delivered. "
                            "Open Security & privacy to retry. If SMTP failed, a local outbox copy was preserved for recovery.",
                            "warning",
                        )
                    else:
                        flash("Your studio account is ready. Welcome to NOVA.", "success")
                    return response

    return render_template("auth/register.html", errors=errors, values=values), (
        400 if errors else 200
    )


@bp.route("/login", methods=["GET", "POST"])
@auth.guest_only
def login():
    errors: list[str] = []
    email = ""
    next_target = auth.safe_next(request.args.get("next") or request.form.get("next"))

    if request.method == "POST":
        email = auth.normalize_email(request.form.get("email", ""))
        password = request.form.get("password", "")
        limiter().hit("login", f"ip:{client_ip()}")
        limiter().hit("login", _email_key(email))

        user = auth.authenticate(email, password) if email and password else None
        if user is None:
            db.audit(
                None,
                "login.failed",
                f"Failed sign-in for {_email_key(email)}",
                ip_hash(),
            )
            errors.append("Email or password is incorrect.")
            return render_template(
                "auth/login.html", errors=errors, email=email, next_target=next_target
            ), 401

        if user["totp_enabled"]:
            return _begin_second_factor(user, next_target, "Password accepted; 2FA required.")
        return _complete_login(user, next_target, "Email and password sign-in.")

    return render_template(
        "auth/login.html", errors=errors, email=email, next_target=next_target
    )


@bp.route("/2fa", methods=["GET", "POST"])
def two_factor():
    if g.get("user") is not None:
        return redirect(url_for("dashboard.overview"))
    challenge = g.get("login_challenge")
    if challenge is None:
        flash("Your sign-in challenge expired. Please sign in again.", "error")
        return redirect(url_for("auth.login"))

    errors: list[str] = []
    if request.method == "POST":
        limiter().hit("totp", f"ip:{client_ip()}")
        limiter().hit("totp", f"challenge:{challenge['id']}")
        code = request.form.get("code", "")
        method = auth.verify_second_factor(challenge["user_id"], code)
        if method is None:
            attempts = auth.register_challenge_failure(challenge["id"])
            db.audit(
                challenge["user_id"],
                "login.2fa_failed",
                f"Invalid second factor; attempt {attempts}.",
                ip_hash(),
            )
            errors.append("That code is not valid. Check your authenticator or use a recovery code.")
            status = 401
        else:
            if not auth.consume_login_challenge(challenge["id"], challenge["user_id"]):
                flash("That sign-in challenge was already used. Please sign in again.", "error")
                return redirect(url_for("auth.login"))
            user = auth.get_user(challenge["user_id"])
            if user is None or user["status"] != "active":
                flash("This account cannot sign in.", "error")
                return redirect(url_for("auth.login"))
            next_target = session.pop("post_2fa_next", "")
            return _complete_login(
                user,
                next_target,
                f"Sign-in completed with 2FA ({method}).",
                recovery_used=(method == "recovery"),
            )

    return render_template(
        "auth/two_factor.html",
        errors=errors,
        challenge=challenge,
        email=challenge["email"],
    ), (401 if errors else 200)


@bp.post("/2fa/cancel")
def cancel_two_factor():
    session.pop("post_2fa_next", None)
    response = redirect(url_for("auth.login"))
    auth.clear_login_cookie(response)
    flash("Two-factor sign-in cancelled.", "info")
    return response


@bp.get("/verify-email/<token>")
def verify_email(token: str):
    row = auth.find_email_token(token, auth.TOKEN_VERIFY_EMAIL)
    if row is None:
        flash("That verification link is invalid, expired or already used.", "error")
        return redirect(url_for("auth.login") if g.get("user") is None else url_for("settings.security"))
    if g.get("user") is not None and g.user["id"] != row["user_id"]:
        flash("That verification link belongs to a different account.", "error")
        return redirect(url_for("settings.security"))

    consumed = auth.consume_email_token(token, auth.TOKEN_VERIFY_EMAIL)
    if consumed is None:
        flash("That verification link is invalid, expired or already used.", "error")
        return redirect(url_for("auth.login"))
    auth.mark_email_verified(row["user_id"])
    db.audit(row["user_id"], "email.verified", "Email address verified.", ip_hash())
    flash("Email address verified. Thank you.", "success")
    if g.get("user") is not None and g.user["id"] == row["user_id"]:
        return redirect(url_for("settings.security"))
    return redirect(url_for("auth.login"))


@bp.get("/verify-email")
@auth.login_required
def verify_email_status():
    return render_template(
        "auth/verify_email.html",
        user=auth.get_user(g.user["id"]),
        email_status=emailer.status(current_app.config),
    )


@bp.post("/verify-email/resend")
@auth.login_required
def resend_verification():
    limiter().hit("email", f"ip:{client_ip()}")
    limiter().hit("email", f"user:{g.user['id']}")
    user = auth.get_user(g.user["id"])
    if user["email_verified"]:
        flash("Your email address is already verified.", "info")
        return redirect(url_for("settings.security"))
    delivery = _queue_verification(user, client_ip())
    if delivery is not None and delivery.delivered:
        if delivery.backend == "outbox":
            flash("A new verification link was written to the local outbox. It expires in 24 hours.", "success")
        else:
            flash("A new verification email was sent. It expires in 24 hours.", "success")
    else:
        flash(
            "The verification email could not be delivered. Check the email configuration. "
            "If SMTP failed, a local outbox copy was preserved for recovery.",
            "error",
        )
    return redirect(url_for("settings.security"))


@bp.route("/forgot-password", methods=["GET", "POST"])
@auth.guest_only
def forgot_password():
    submitted = False
    errors: list[str] = []
    email = ""
    if request.method == "POST":
        email = auth.normalize_email(request.form.get("email", ""))
        limiter().hit("reset", f"ip:{client_ip()}")
        limiter().hit("reset", _email_key(email))
        submitted = True
        if not auth.valid_email(email):
            errors.append("Enter a valid email address.")
        else:
            user = auth.get_user_by_email(email)
            if user is not None and user["status"] == "active":
                _queue_password_reset(user, client_ip())
        if not errors:
            return render_template(
                "auth/forgot_password.html",
                submitted=True,
                email=email,
                errors=[],
            )
    return render_template(
        "auth/forgot_password.html", submitted=submitted, email=email, errors=errors
    ), (400 if errors else 200)


@bp.route("/reset-password/<token>", methods=["GET", "POST"])
@auth.guest_only
def reset_password(token: str):
    row = auth.find_email_token(token, auth.TOKEN_RESET_PASSWORD)
    if row is None:
        return render_template(
            "auth/reset_password.html",
            invalid=True,
            token="",
            errors=[],
        ), 400
    user = auth.get_user(row["user_id"])
    if user is None or user["status"] != "active":
        return render_template(
            "auth/reset_password.html", invalid=True, token="", errors=[]
        ), 400
    errors: list[str] = []
    if request.method == "POST":
        limiter().hit("reset", f"ip:{client_ip()}")
        password = request.form.get("password", "")
        confirm = request.form.get("confirm_password", "")
        errors.extend(auth.password_errors(password, user["email"]))
        if password != confirm:
            errors.append("The two passwords do not match.")
        if not errors:
            consumed = auth.consume_email_token(token, auth.TOKEN_RESET_PASSWORD)
            if consumed is None:
                return render_template(
                    "auth/reset_password.html", invalid=True, token="", errors=[]
                ), 400
            auth.set_password(user["id"], password)
            revoked = auth.revoke_all_sessions(user["id"])
            db.audit(
                user["id"],
                "password.reset",
                f"Password reset completed; {revoked} session(s) revoked.",
                ip_hash(),
            )
            session.clear()
            response = redirect(url_for("auth.login"))
            auth.clear_auth_cookie(response)
            auth.clear_login_cookie(response)
            flash("Password updated. Every previous session has been signed out.", "success")
            return response
    return render_template(
        "auth/reset_password.html", invalid=False, token=token, errors=errors, email=user["email"]
    ), (400 if errors else 200)


@bp.get("/google")
def google_start():
    status = google_oauth.status(current_app.config)
    if not status.enabled:
        return render_template("google_not_configured.html", google=status), 503
    limiter().hit("oauth", f"ip:{client_ip()}")
    mode = "link" if g.get("user") is not None else "login"
    next_path = request.args.get("next", "")
    if next_path:
        next_path = auth.safe_next(next_path)
    state, nonce, verifier = auth.create_oauth_state(
        mode, g.user["id"] if mode == "link" else None, next_path
    )
    url = google_oauth.build_authorization_url(current_app.config, state, nonce, verifier)
    if not url:
        return render_template("google_not_configured.html", google=status), 503
    db.audit(
        g.user["id"] if mode == "link" else None,
        "oauth.started",
        "Google OAuth redirect started (openid email profile).",
        ip_hash(),
    )
    return redirect(url)


@bp.get("/google/callback")
def google_callback():
    status = google_oauth.status(current_app.config)
    if not status.enabled:
        return render_template("google_not_configured.html", google=status), 503

    error = request.args.get("error", "")
    if error:
        db.audit(None, "oauth.denied", "Google sign-in was cancelled or denied.", ip_hash())
        flash("Google sign-in was cancelled. No account was changed.", "info")
        return redirect(url_for("auth.login"))

    state_value = request.args.get("state", "")
    state = auth.consume_oauth_state(state_value)
    if state is None:
        db.audit(None, "oauth.state_rejected", "OAuth state missing, expired or replayed.", ip_hash())
        return render_template(
            "errors/error.html",
            code=400,
            title="Sign-in link expired",
            message="The Google sign-in state was invalid or already used. Start again from the sign-in page.",
        ), 400

    code = request.args.get("code", "")
    try:
        tokens = google_oauth.exchange_code(current_app.config, code, state["code_verifier"])
        claims = google_oauth.verify_id_token(
            current_app.config, tokens["id_token"], state["nonce"]
        )
    except google_oauth.OAuthError as exc:
        db.audit(None, "oauth.failed", f"OAuth failure code={exc.code}.", ip_hash())
        flash(exc.message, "error")
        return redirect(url_for("auth.login"))

    subject = str(claims["sub"])
    google_email = auth.normalize_email(claims["email"])
    display_name = str(claims.get("name") or google_email.split("@")[0])[:60]
    avatar = str(claims.get("picture") or "")
    connection = auth.google_connection_for_subject(subject)

    if state["mode"] == "link":
        if g.get("user") is None or g.user["id"] != state["user_id"]:
            flash("Sign in to NOVA again before linking a Google account.", "error")
            return redirect(url_for("auth.login"))
        if connection is not None:
            if connection["user_id"] == state["user_id"]:
                flash("This Google account is already linked.", "info")
                return redirect(url_for("settings.security"))
            db.audit(g.user["id"], "oauth.link_conflict", "Google account already linked elsewhere.", ip_hash())
            flash("That Google account is already linked to another NOVA account.", "error")
            return redirect(url_for("settings.security"))
        if google_email != auth.normalize_email(g.user["email"]):
            db.audit(g.user["id"], "oauth.email_mismatch", "Google email did not match account email.", ip_hash())
            flash(
                "The Google account email must match your NOVA account email before linking.",
                "error",
            )
            return redirect(url_for("settings.security"))
        try:
            auth.link_google_account(state["user_id"], subject, google_email, display_name, avatar)
        except Exception:
            current_app.logger.exception("google link failed")
            flash("The Google account could not be linked. It may already be attached.", "error")
            return redirect(url_for("settings.security"))
        db.audit(state["user_id"], "oauth.linked", "Google account linked by signed-in owner.", ip_hash())
        flash("Google sign-in linked to your account.", "success")
        return redirect(url_for("settings.security"))

    # Login mode. A Google subject already linked wins; otherwise a verified
    # Google email may attach to exactly one existing NOVA account.
    user = None
    if connection is not None:
        user = auth.get_user(connection["user_id"])
        if user is None or user["status"] != "active":
            flash("That linked NOVA account is not available.", "error")
            return redirect(url_for("auth.login"))
    else:
        existing = auth.get_user_by_email(google_email)
        if existing is not None and existing["status"] == "active":
            if not existing["email_verified"]:
                # Pre-hijack protection: an unverified local account must prove
                # its password before a Google identity can attach to it.
                db.audit(
                    existing["id"],
                    "oauth.link_requires_password",
                    "Verified Google email matched an unverified local account.",
                    ip_hash(),
                )
                flash(
                    "An unverified NOVA account already uses this email. Sign in with its "
                    "password, then link Google from Security & privacy.",
                    "error",
                )
                return redirect(url_for("auth.login"))
            if auth.google_connection_for_user(existing["id"]) is not None:
                db.audit(existing["id"], "oauth.link_conflict", "Account already has a Google link.", ip_hash())
                flash("This email already has a different Google account linked.", "error")
                return redirect(url_for("auth.login"))
            try:
                auth.link_google_account(existing["id"], subject, google_email, display_name, avatar)
            except Exception:
                current_app.logger.exception("google account link failed")
                flash("This Google account could not be linked safely.", "error")
                return redirect(url_for("auth.login"))
            db.audit(existing["id"], "oauth.linked", "Existing account linked after verified Google email.", ip_hash())
            user = existing
        elif existing is not None:
            flash("This account cannot sign in.", "error")
            return redirect(url_for("auth.login"))
        else:
            try:
                user_id = auth.create_google_user(google_email, display_name, client_ip())
                auth.link_google_account(user_id, subject, google_email, display_name, avatar)
            except Exception:
                current_app.logger.exception("google account creation failed")
                flash("The Google account could not be created. Please try again.", "error")
                return redirect(url_for("auth.login"))
            db.audit(user_id, "oauth.linked", "Google account created and linked.", ip_hash())
            user = auth.get_user(user_id)

    if user["totp_enabled"]:
        return _begin_second_factor(
            user, state["next_path"], "Google sign-in accepted; 2FA required."
        )
    db.audit(user["id"], "oauth.login", "Google sign-in completed.", ip_hash())
    return _complete_login(
        user, state["next_path"], "Google sign-in completed.", auth_method="google"
    )


@bp.post("/logout")
@auth.login_required
def logout():
    session_row = g.auth_session
    if session_row is not None:
        auth.revoke_session(session_row["id"], g.user["id"])
        db.audit(g.user["id"], "logout", "Signed out of this device.", ip_hash())
    session.clear()
    response = redirect(url_for("public.landing"))
    auth.clear_auth_cookie(response)
    auth.clear_login_cookie(response)
    flash("You have been signed out.", "success")
    return response
