"""NOVA AI Studios application factory."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from flask import Flask, make_response, render_template, request

from . import auth, db, google_oauth, navigation, security, scheduler
from .config import APP_VERSION, build_config

# Single source of truth for the version shown by the app, docs and CLI.
__version__ = APP_VERSION


def _fmt_datetime(value, fmt: str = "%d %b %Y, %H:%M UTC") -> str:
    if not value:
        return "—"
    try:
        parsed = datetime.fromisoformat(str(value))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc).strftime(fmt)
    except (TypeError, ValueError):
        return str(value)


def _initials(name: str) -> str:
    parts = [part for part in (name or "").split() if part]
    if not parts:
        return "N"
    return "".join(part[0].upper() for part in parts[:2])


def _device_label(user_agent: str) -> str:
    ua = (user_agent or "").lower()
    if not ua:
        return "Unknown device"
    if "android" in ua:
        return "Android device"
    if "iphone" in ua or "ipad" in ua or "ios" in ua:
        return "Apple mobile device"
    if "windows" in ua:
        return "Windows browser"
    if "mac os" in ua or "macintosh" in ua:
        return "Mac browser"
    if "linux" in ua:
        return "Linux browser"
    return "Web browser"


def create_app(test_config: dict | None = None) -> Flask:
    config = build_config(test_config)
    app = Flask(__name__, template_folder="templates", static_folder="static")
    app.config.update(config)

    # Flash messages live in a signed cookie with a separate name from the
    # opaque server-side auth session cookie.
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    app.config["SESSION_COOKIE_SECURE"] = bool(config.get("COOKIE_SECURE"))
    app.config["SESSION_REFRESH_EACH_REQUEST"] = False
    app.config["MAX_CONTENT_LENGTH"] = config["MAX_CONTENT_LENGTH"]

    data_dir = Path(app.config["DATA_DIR"])
    data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)

    db.init_app(app)
    security.init_app(app)
    auth.init_app(app)

    from .routes import auth_routes, dashboard, modules, public, settings
    # Phase 4-9 route modules attach their routes to the shared ``modules``
    # blueprint. Import them before the blueprint is registered.
    from .routes import (  # noqa: F401
        assistant,
        calendar,
        analytics,
        history,
        intelligence,
        library,
        production,
        research,
        review,
        studios,
        uploads,
    )

    app.register_blueprint(public.bp)
    app.register_blueprint(auth_routes.bp)
    app.register_blueprint(dashboard.bp)
    app.register_blueprint(modules.bp)
    app.register_blueprint(settings.bp)

    app.jinja_env.filters["fmt_datetime"] = _fmt_datetime
    app.jinja_env.filters["initials"] = _initials
    app.jinja_env.filters["device_label"] = _device_label
    app.jinja_env.globals["csrf_token"] = security.csrf_token
    app.jinja_env.globals["nav_sections"] = navigation.NAV_SECTIONS

    @app.context_processor
    def _globals():
        return {
            "app_name": app.config["APP_NAME"],
            "app_tagline": app.config["APP_TAGLINE"],
            "app_version": app.config["APP_VERSION"],
            "phase": app.config["PHASE"],
            "google": google_oauth.status(app.config),
            "active_endpoint": request.endpoint or "",
            "request_path": request.path,
            "current_year": datetime.now(timezone.utc).year,
        }

    @app.get("/favicon.ico")
    def favicon():
        return app.send_static_file("img/favicon.svg")

    @app.errorhandler(400)
    def bad_request(_error):
        return render_template(
            "errors/error.html",
            code=400,
            title="That request could not be read",
            message="The form was incomplete or malformed. Go back and try again.",
        ), 400

    @app.errorhandler(403)
    def forbidden(_error):
        return render_template(
            "errors/error.html",
            code=403,
            title="Request blocked",
            message=(
                "The security check failed. Your session may have expired, or the form "
                "was submitted from another site. Reload the page and try again."
            ),
        ), 403

    @app.errorhandler(404)
    def not_found(_error):
        return render_template(
            "errors/error.html",
            code=404,
            title="Page not found",
            message="That page does not exist, or it belongs to another account.",
        ), 404

    @app.errorhandler(413)
    def too_large(_error):
        return render_template(
            "errors/error.html",
            code=413,
            title="Request too large",
            message="The request exceeded the configured form or upload size limit. Please use a smaller file.",
        ), 413

    @app.errorhandler(security.RateLimited)
    def rate_limited(error: security.RateLimited):
        retry = int(error.retry_after)
        body = render_template(
            "errors/error.html",
            code=429,
            title="Too many attempts",
            message=(
                "For your security, this action is temporarily paused. "
                f"Try again in about {max(1, retry // 60)} minute(s)."
            ),
        )
        response = make_response(body, 429)
        response.headers["Retry-After"] = str(retry)
        return response

    @app.errorhandler(500)
    def server_error(_error):
        app.logger.exception("unhandled server error on %s", request.path)
        return render_template(
            "errors/error.html",
            code=500,
            title="Something went wrong",
            message="The error was logged without any secret or password. Please try again.",
        ), 500

    # Start local background automation (calendar scheduler + upload worker).
    # Disabled under TESTING; runs as daemon threads so they do not block shutdown.
    _loops = scheduler.BackgroundLoops(app)
    _loops.start()
    app.extensions["nova_background_loops"] = _loops

    return app
